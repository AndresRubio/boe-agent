"""The project's only definition of a Spanish NIF: its shapes, extraction from `beneficiario`, `legal_form`, `is_ute`.

- A second copy would diverge.
- `LEGAL_PERSON_LETTERS` has a twin in SQL (a generated column): change both in the same commit.
- The check digit is not validated.
- What the source masked is never rebuilt."""

from __future__ import annotations

import re

#: The shapes a `beneficiario` prefix can take, mirroring the CHECK. `\Z` and never `$`: Python's `$` also matches
#: before a final newline, PostgreSQL's does not.
DNI = re.compile(r"^[0-9]{8}[A-Z]\Z")
NIE = re.compile(r"^[XYZ][0-9]{7}[A-Z]\Z")
CIF = re.compile(r"^[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]\Z")

#: The prefixes the RGAT (RD 1065/2007, arts. 19.2 and 20.2) reserves for natural persons: `K` under 14, `L`
#: residents abroad, `M` foreigners without NIE. Seven alphanumerics, and `extract_nif` does not use them.
K = re.compile(r"^K[0-9A-Z]{7}[A-Z]\Z")
L = re.compile(r"^L[0-9A-Z]{7}[A-Z]\Z")
M = re.compile(r"^M[0-9A-Z]{7}[A-Z]\Z")

#: The seventeen letters Orden EHA/451/2008 (arts. 2 to 5) gives legal persons and entities without personality.
LEGAL_PERSON_LETTERS = frozenset("ABCDEFGHJNPQRSUVW")


def extract_nif(beneficiary: str) -> str | None:
    """The first token of `beneficiary`, upper-cased, if it is a DNI, NIE or CIF; else `None`.

    A grant whose NIF is not recognised is counted as unattributed, with a denominator."""
    if not beneficiary.strip():
        return None
    first_token = beneficiary.split()[0].upper()
    if DNI.match(first_token) or NIE.match(first_token) or CIF.match(first_token):
        return first_token
    return None


def _normalized_non_empty(nif: str) -> str:
    """`nif` stripped and upper-cased; raises `ValueError` if nothing is left.

    A raw prefix such as `u40262008` would otherwise not be seen as a UTE."""
    nif = nif.strip().upper()
    if not nif:
        raise ValueError("nif cannot be empty or blank")
    return nif


def legal_form(nif: str) -> str | None:
    """The first letter of `nif` if it is one of `LEGAL_PERSON_LETTERS`, else `None`, like the generated column.

    `nif IS NOT NULL AND legal_form IS NULL` is a population to count, so a `K` must not pass as a legal form."""
    nif = _normalized_non_empty(nif)
    initial = nif[0]
    return initial if initial in LEGAL_PERSON_LETTERS else None


def is_ute(nif: str) -> bool:
    """True if the legal form is `U`, a temporary joint venture. A natural person gives `False`, not NULL: not being
    a UTE is knowledge."""
    return legal_form(nif) == "U"


def has_natural_person_shape(nif: str) -> bool:
    """True for a DNI, a NIE or a `K`, `L` or `M` number.

    Those three count because the CIF class (`[A-HJ-NP-SUVW]`, which spans `J` to `N`) also accepts them."""
    nif = _normalized_non_empty(nif)
    return bool(DNI.match(nif) or NIE.match(nif) or K.match(nif) or L.match(nif) or M.match(nif))
