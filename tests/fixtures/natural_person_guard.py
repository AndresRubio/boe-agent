"""Decides whether a captured BDNS record may be committed under `tests/fixtures/`.

A file in git is persistence, and no natural person goes into git. `review` flags a record whose
`beneficiario` carries a mask or the NIF of a natural person, or that has no Spanish NIF and no entry
in the two curated lists. Only `beneficiario` and `idPersona` are read, which is narrower than a
sweep of every field.

The capture scripts and the tests share this module. What to do with a flagged record is in
`tests/fixtures/README.md`: read it before fabricating anything, and never lower the guard.
"""

from __future__ import annotations

import hashlib
import re
from typing import NamedTuple

from boe_agent.domain.mask import contains_mask
from boe_agent.domain.nif import extract_nif, has_natural_person_shape

#: NIF initials the AEAT gives to natural persons and the CIF expression accepts.
NATURAL_PERSON_NIF_PREFIXES = ("K", "L", "M")

#: `idPersona -> (first token, fingerprint of `beneficiario`, legal form)` for the records without a
#: Spanish NIF in `organisations_2025-11-20.json`, each read by hand. No rule on the name decides.
#: The list covers one day: add to it after reading a record, or fabricate the record.
REVIEWED_ENTITIES_WITHOUT_NIF: dict[int, tuple[str, str, str]] = {
    6276670: ("000001045470", "5cb31ba5767169b6", "Ltd. (Irish or British limited company)"),
    7635767: ("126/5774/1657", "b1a61144da9f6432", "e.V. (German registered association)"),
    7635847: ("241/107/40294", "783fa722f8a12471", "e.V. (German registered association)"),
    7635850: ("342/5926/0790", "1ad74dc57ba89dfe", "e.V. (German registered association)"),
    7718842: ("17/402/03297", "af06b740fe82537a", "e.V. (German registered association)"),
    7718868: ("351/5913/0515", "2bf701a38f9b03f1", "e.V. (German registered association)"),
    7718959: ("17/442/09664", "b023492d66f223fa", "e.V. (German registered association)"),
    7718960: ("88047/24505", "bd0ed2d9c83a9aa4", "e.V. (German registered association)"),
    7718961: ("114/5876/4406", "a764fe3ba5871b17", "e.V. (German registered association)"),
    7718962: ("35022/74398", "3fd832b1c08ff36b", "e.V. (German registered association)"),
    8107999: ("206/5854/0343", "e22124dfea7b4a67", "e.V. (German registered association)"),
    16232780: ("U800349X", "3a5f245ae41e9b21", "foundation"),
    17309772: ("59338/09171", "5b3943b19d7f8b3e", "e.V. (German registered association)"),
    17309773: ("27/664/57263", "2c1f8d618995b084", "e.V. (German registered association)"),
    17309774: ("61018/09653", "296577b347a2f6bd", "e.V. (German registered association)"),
    17309776: ("60/142/01058", "930dd5e219dd9904", "e.V. (German registered association)"),
    17594550: ("112/5741/2489", "b49da64b74cbae8f", "e.V. (German registered association)"),
    17594551: ("206/5853/0190", "1bd6e7903663ef74", "e.V. (German registered association)"),
    17594552: ("124/107/40727", "e6fa46965d222e5b", "e.V. (German registered association)"),
    17594553: ("48149/290732", "2560e12340f837f5", "centre (association of Spaniards abroad)"),
    18406692: ("019002022115", "e2951fbeefa0aa37", "municipal body"),
    18930462: ("000800468660", "3509902bb8a72a1c", "centre (association of Spaniards abroad)"),
    19142306: ("001006953024", "bfee42cd2534e83e", "centre (association of Spaniards abroad)"),
    19387099: ("008000345862", "061a9636cf1eb887", "centre (association of Spaniards abroad)"),
    19834217: ("47/25073616", "7f0978aece648f3e", "e.V. (German registered association)"),
    21282304: ("091975081001", "0efd49dc9213b5ec", "foundation"),
    21282886: ("000919133645", "0d79b1bd36c12830", "association"),
    21312559: ("27/662/53739", "fee67a4c198a7fe8", "e.V. (German registered association)"),
    21363769: ("00P960605AV7", "f145820739b32ce9", "services company"),
    21363830: ("000052124935", "21b23aab5548f9f7", "office (NGO)"),
    21549371: ("043003231108", "29ba834c65aa8989", "centre (association of Spaniards abroad)"),
}

#: `fabricated idPersona -> (fabricated first token, fingerprint, shape it replaces)`, never a name.
#: A record invented to replace a natural person is neither unreviewed nor a real reviewed entity.
#: Empty because the captured population fixtures needed none.
FABRICATED_ENTITIES_WITHOUT_NIF: dict[int, tuple[str, str, str]] = {}

#: Three reviewed entities repeat a long token (in 5, 6 and 9 tokens). The ceiling keeps the safety
#: net from flagging them.
NAME_TOKEN_CEILING = 4


def beneficiary_fingerprint(beneficiary: str) -> str:
    """Fingerprint of `beneficiario` exactly as the source published it.

    It detects drift from what was read and lets the list avoid writing a name. It is not a defence
    against somebody editing the list by hand."""
    return hashlib.sha256(beneficiary.encode("utf-8")).hexdigest()[:16]


class Suspicion(NamedTuple):
    """A record that cannot be written without fabricating it first.

    It carries the id and the cut, never the name: the record may be a person."""

    record_id: object
    cut: str


def long_tokens(name: str) -> list[str]:
    """The tokens of three or more characters in `name`, upper-cased.

    Single letters are not joined, so initials never turn into a legal form."""
    return [t for t in re.split(r"[^0-9A-Za-zÀ-ÖØ-öø-ÿ]+", name.upper()) if len(t) >= 3]


def has_person_name_shape(name: str) -> bool:
    """Whether a short `name` repeats a token, as in BDNS's `SURNAME NAME SURNAME` for persons.

    A safety net that can only add suspicion on a reviewed entry. It misses two different surnames,
    the usual Spanish shape, so only the review protects against a wrong entry in the list."""
    tokens = long_tokens(name)
    if not tokens or len(tokens) > NAME_TOKEN_CEILING:
        return False
    return len(tokens) != len(set(tokens))


def name_without_identifier(beneficiary: str) -> str:
    """Everything after the first token, which in BDNS is the identifier."""
    parts = beneficiary.split(maxsplit=1)
    return parts[1] if len(parts) > 1 else ""


def review(records: list[dict]) -> list[Suspicion]:
    """The records that may not be committed as they are.

    An empty list is the only answer that lets a file be written."""
    suspicions: list[Suspicion] = []
    for record in records:
        beneficiary = record.get("beneficiario")
        if not isinstance(beneficiary, str):
            suspicions.append(Suspicion(record.get("id"), "unreadable beneficiary"))
            continue

        # Cut 1: a mask in any position, as the schema rejects it. `<valid CIF> ***1234* <name>`
        # is a person.
        if contains_mask(beneficiary):
            suspicions.append(Suspicion(record.get("id"), "mask"))
            continue

        nif = extract_nif(beneficiary)
        if nif is not None:
            # Cut 2. The prefix test also catches a K, L or M with a numeric control character, which
            # the domain predicate rejects as malformed. What goes into git errs towards person.
            if has_natural_person_shape(nif) or nif[0] in NATURAL_PERSON_NIF_PREFIXES:
                suspicions.append(Suspicion(record.get("id"), "natural person nif"))
            continue

        # Cut 3: no Spanish NIF. Flagged unless one of the two lists holds the entity. No list
        # holds a record without `idPersona`.
        person_id = record.get("idPersona")
        fabricated = (
            None if person_id is None else FABRICATED_ENTITIES_WITHOUT_NIF.get(person_id)
        )
        entry = fabricated or (
            None if person_id is None else REVIEWED_ENTITIES_WITHOUT_NIF.get(person_id)
        )
        if entry is None:
            suspicions.append(Suspicion(record.get("id"), "unreviewed"))
            continue
        token, fingerprint, _justification = entry
        # `split()[:1]`: a blank beneficiary must be flagged. An IndexError would end the sweep and
        # hide every other suspicion.
        if beneficiary.split()[:1] != [token] or beneficiary_fingerprint(beneficiary) != fingerprint:
            suspicions.append(Suspicion(record.get("id"), "beneficiary changed"))
            continue
        # A fabricated name is invented on purpose and may have any shape.
        if fabricated is None and has_person_name_shape(name_without_identifier(beneficiary)):
            suspicions.append(Suspicion(record.get("id"), "name shape"))
    return suspicions


def review_lists() -> list[str]:
    """Problems in the two lists, whatever the fixtures hold. An empty list is correct.

    An id in both would let `review` pick one in silence."""
    problems = []
    for person_id in set(REVIEWED_ENTITIES_WITHOUT_NIF) & set(FABRICATED_ENTITIES_WITHOUT_NIF):
        problems.append(f"idPersona {person_id} is in both lists")
    for name, listing in (
        ("REVIEWED", REVIEWED_ENTITIES_WITHOUT_NIF),
        ("FABRICATED", FABRICATED_ENTITIES_WITHOUT_NIF),
    ):
        for person_id, (token, fingerprint, justification) in listing.items():
            if not token.strip() or not justification.strip():
                problems.append(f"{name}[{person_id}] has an empty field")
            if len(fingerprint) != 16:
                problems.append(f"{name}[{person_id}] has no fingerprint")
    return problems
