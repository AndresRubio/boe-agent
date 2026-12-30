"""Fabricates every natural person in a BOE document before it becomes a fixture.

A file in git is persistence. The BOE keeps its awardees in `l0_documents`, a fixture does not. The
source gives no way to tell a self-employed person from a company, so every field that can hold a
person is fabricated, companies included. An address is replaced only next to a masked NIF.

Four places carry persons: the signature line, the awardees, the titles of the whole summary
(section 2A names people) and the address of a masked awardee. Fabricated names keep the shape of the
originals and the same input gives the same output. See `tests/fixtures/README.md`.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable

from boe_agent.domain.mask import contains_mask

#: How the BOE introduces a natural person in a title.
COURTESY_TITLES = r"(?:don|doña|D\.ª|Dña\.|D\.)"

#: Capitalised tokens with the lower-case particles of Spanish surnames, as in
#: `don Juan Carlos Pérez de la Fuente`.
_NAME = r"(?:[A-ZÁÉÍÓÚÑÜ][\wÁÉÍÓÚÑÜáéíóúñü'’-]*|de|del|la|las|los|y|i)"
PERSON_PATTERN = re.compile(
    rf"\b({COURTESY_TITLES})\s+((?:{_NAME})(?:\s+{_NAME}){{0,5}})",
    re.UNICODE,
)

#: The signature line, `Madrid, 6 de marzo de 2025.- <office>, <NAME>.`: only the last segment is
#: replaced, because the office belongs to the body.
SIGNATURE_PATTERN = re.compile(
    r"(\.-\s*[^<]*?,\s*)([^,<]+?)(\.\s*)$",
    re.UNICODE,
)

#: The `<dt>` heading the awardee block, whose `<dd>` nests a `<dl>` with the names. The field
#: number is no help: `12.` is the awardees in 26 captured notices and the procedure type in 14.
AWARDEES_HEADING_PATTERN = re.compile(
    r"<dt>[^<]*(?:djudicatari|ontratista|mpresa adjudicad)[^<]*</dt>\s*<dd>",
    re.IGNORECASE | re.UNICODE,
)

#: Inside that block, the pair that holds the name.
NAME_PATTERN = re.compile(
    r"(<dt>[^<]*Nombre:\s*</dt>\s*<dd>)([^<]*)(</dd>)", re.UNICODE
)

#: One awardee: from its `Nombre:` to the next one or the end. A notice with lots has several.
AWARDEE_PATTERN = re.compile(r"<dt>[^<]*Nombre:(?:(?!<dt>[^<]*Nombre:).)*", re.DOTALL)

#: The fields of an address, without the full stop that ends each value.
ADDRESS_PATTERN = re.compile(
    r"(<dt>[^<]*(Dirección|Localidad|Código postal):\s*</dt>\s*<dd>)([^<]*?)(\.?\s*</dd>)",
    re.UNICODE,
)


def _block_after(xml: str, open_dd_end: int) -> int:
    """Where the `<dd>` that opens at `open_dd_end` closes.

    Depth is counted because the awardee block nests `<dd>` elements: a non-greedy match would cut it
    just before the names."""
    depth = 1
    for m in re.finditer(r"</?dd\b[^>]*>", xml[open_dd_end:]):
        depth += -1 if m.group(0).startswith("</") else 1
        if depth == 0:
            return open_dd_end + m.start()
    return len(xml)



def _in_each_block(xml: str, changes: Callable[[str], str]) -> str:
    """`xml` with `changes` applied to each awardee block, and only there."""
    output, cursor = [], 0
    for m in AWARDEES_HEADING_PATTERN.finditer(xml):
        end_at = _block_after(xml, m.end())
        output += [xml[cursor:m.end()], changes(xml[m.end():end_at])]
        cursor = end_at
    output.append(xml[cursor:])
    return "".join(output)


#: Fabricated names are built by combination: a short list would merge several awardees into one,
#: which invents a fact about the source. The words are Spanish, like the text they stand in for.
_FIRST_NAME_POOL = [
    "Álvaro", "Beatriz", "Carlos", "Dolores", "Emilio",
    "Fátima", "Gonzalo", "Helena", "Ignacio", "Julia",
]
_SURNAME_POOL = [
    "Fabricado", "Sintético", "Supuesto", "Figurado", "Ficticio",
    "Inventado", "Simulado", "Postizo", "Aparente", "Nominal",
]
_ORDINALS = [
    "Uno", "Dos", "Tres", "Cuatro", "Cinco",
    "Seis", "Siete", "Ocho", "Nueve", "Diez",
]
_TRADES = [
    "Suministros", "Servicios", "Construcciones", "Tecnologías",
    "Consultoría", "Ingeniería", "Montajes", "Logística",
    "Mantenimientos", "Instalaciones",
]
_SHAPES = ["S.A.", "S.L.", "S.L.U.", "S.A.U."]


def _person(i: int) -> str:
    """Three tokens, like the names it replaces. 100 distinct before repeating."""
    name = _FIRST_NAME_POOL[i % len(_FIRST_NAME_POOL)]
    surname = _SURNAME_POOL[(i // len(_FIRST_NAME_POOL)) % len(_SURNAME_POOL)]
    return f"{name} {surname} {_ORDINALS[i % len(_ORDINALS)]}"


def _entity(i: int) -> str:
    """A company name with its legal form. 400 distinct before repeating."""
    trade = _TRADES[i % len(_TRADES)]
    ordinal = _ORDINALS[(i // len(_TRADES)) % len(_ORDINALS)]
    shape = _SHAPES[(i // (len(_TRADES) * len(_ORDINALS))) % len(_SHAPES)]
    return f"{trade} Fabricados {ordinal}, {shape}"


#: What each family builds from its index. The three address ones keep the shape of the field, and
#: no Spanish postcode starts with 000.
_GENERATORS: dict[str, Callable[[int], str]] = {
    "person": _person,
    "entity": _entity,
    "Dirección": lambda i: f"Calle Fabricada {i + 1}",
    "Localidad": lambda i: f"Localidad Fabricada {i + 1}",
    "Código postal": lambda i: f"{i + 1:05d}",
}


class Substituter:
    """Fabricates names deterministically and counts what it fabricated."""

    def __init__(self) -> None:
        #: `(family, fingerprint of the original) -> substitute`.
        self.assigned: dict[tuple[str, str], str] = {}
        self.tallies: dict[str, int] = {"signature": 0, "awardee": 0, "title": 0, "address": 0}

    @staticmethod
    def _fingerprint(original: str) -> str:
        """Ties a substitute to its original without writing the original."""
        return hashlib.sha256(original.strip().encode("utf-8")).hexdigest()[:16]

    def _fabricate(self, family: str, original: str) -> str:
        """A distinct original gets a distinct substitute, and that is checked."""
        key = (family, self._fingerprint(original))
        if key not in self.assigned:
            # Counted per family, so that one does not advance the index of another.
            i = sum(1 for k in self.assigned if k[0] == family)
            value = _GENERATORS[family](i)
            if value in self.assigned.values():
                raise RuntimeError(
                    f"the {family} generator repeated {value!r} with {i} assigned: "
                    f"two distinct identities would fall on one"
                )
            self.assigned[key] = value
        return self.assigned[key]

    def person(self, carrier: str, original: str) -> str:
        self.tallies[carrier] += 1
        return self._fabricate("person", original)

    def entity(self, carrier: str, original: str) -> str:
        self.tallies[carrier] += 1
        return self._fabricate("entity", original)

    def address(self, field_name: str, original: str) -> str:
        self.tallies["address"] += 1
        return self._fabricate(field_name, original)

    # The four carriers

    def in_title(self, title: str) -> str:
        """Every name after a courtesy title."""
        return PERSON_PATTERN.sub(
            lambda m: f"{m.group(1)} {self.person('title', m.group(2))}", title
        )

    def in_signature(self, paragraph: str) -> str:
        """The name at the end of a signature line."""
        return SIGNATURE_PATTERN.sub(
            lambda m: f"{m.group(1)}{self.person('signature', m.group(2))}{m.group(3)}",
            paragraph,
        )

    def in_notice(self, xml: str) -> str:
        """Every carrier a notice can hold."""
        xml = self.in_addresses(self._in_awardees(xml))
        # The signature is in the last <p> of <texto>.
        def _signature(m: re.Match) -> str:
            return f"{m.group(1)}{self.in_signature(m.group(2))}{m.group(3)}"

        xml = re.sub(r"(<p[^>]*>)([^<]*)(</p>)", _signature, xml)
        # And a safety net: any courtesy title anywhere.
        return self.in_title(xml)

    def _in_awardees(self, xml: str) -> str:
        """Every `Nombre:` inside the awardee block, company or not: the BOE masks the NIF of some
        awardees and publishes the name next to it."""
        return _in_each_block(xml, lambda block: NAME_PATTERN.sub(
            lambda n: f"{n.group(1)}{self.entity('awardee', n.group(2))}{n.group(3)}",
            block,
        ))

    def in_addresses(self, xml: str) -> str:
        """Street, town and postcode of each awardee whose NIF is masked. The rest stays."""
        def _one(m: re.Match) -> str:
            if not contains_mask(m.group(0)):
                return m.group(0)
            return ADDRESS_PATTERN.sub(
                lambda d: f"{d.group(1)}{self.address(d.group(2), d.group(3))}{d.group(4)}",
                m.group(0),
            )

        return _in_each_block(xml, lambda block: AWARDEE_PATTERN.sub(_one, block))

    def in_summary(self, node):
        """Every `titulo` of the whole summary: the walker stores the whole document, not only 5A."""
        if isinstance(node, dict):
            return {
                k: (self.in_title(v) if k == "titulo" and isinstance(v, str)
                    else self.in_summary(v))
                for k, v in node.items()
            }
        if isinstance(node, list):
            return [self.in_summary(x) for x in node]
        return node

    def report(self) -> str:
        total = sum(self.tallies.values())
        detail = ", ".join(f"{k}={v}" for k, v in sorted(self.tallies.items()))
        return f"{total} substitutions ({detail}); {len(self.assigned)} distinct originals"
