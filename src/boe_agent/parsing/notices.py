"""Parser of BOE contract notices: XML in, contracts out. It takes the stored text and opens nothing.

- Returns a non-empty list of contracts or one quarantine.
- Blocks are found by their label, never by their number, which changes between templates.
- A key of three segments (`12.1.1`) carries the lot in the middle one; two segments carry no lot.
- Each awardee takes the amount of its own contract, matched by key segments, never by order.
- Offer values and offer counts are not stored; L0 keeps the exact bytes.

What each field holds is in `docs/sources/boe.md`."""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from decimal import Decimal, InvalidOperation
from typing import NamedTuple

from boe_agent.domain.errors import IngestError

#: Goes up when the computation of `row_hash` changes, so that reprocessing the same bytes does not read as a change.
PARSER_VERSION = "anuncios_l1/8"

#: The mode that awards. `Licitación` calls for tenders and `Otros` is something else.
AWARDING_MODE = "Formalización contrato"

#: Modes that state the notice awards nothing. An allow list: a missing, empty or unknown mode states nothing, so
#: no contract or quarantine closes on it. `Otros` stays out because it holds some awards (docs/sources/boe.md).
NON_AWARD_NOTICE_MODES = frozenset({"Licitación"})

#: The text of the first `<modalidad>`, compared with `AWARDING_MODE` once stripped. `v_coverage` repeats the test
#: in SQL, and `tests/db/test_coverage_text.py` ties the two copies.
NOTICE_MODE_PATTERN = r"<modalidad[^>]*>([^<]*)<"

#: Block labels the parser anchors on. Never a number.
AWARDEES_LABEL = "Adjudicatarios"
VALUES_LABEL = "Valor de las ofertas"

#: The field of the value block that is a contract amount.
FACE_AMOUNT_FIELD = "seleccionada"

#: The buyer's block label and the two fields known by name. Its NIF is found like the awardee's, by
#: «identificación» and «fiscal».
CONTRACTING_AUTHORITY_LABEL = "Poder adjudicador"
NAME_FIELD = "Nombre"
NUTS_FIELD = "NUTS"

#: The two `<analisis>` elements that are stored, as tree paths. The path starts at `analisis/` on purpose: a
#: `<tipo>` or a `<procedimiento>` elsewhere is another thing.
PROCEDURE_ELEMENT = "analisis/procedimiento"
KIND_ELEMENT = "analisis/tipo"

#: The CPV that every formalization publishes, read from the tree. The codes in the free text are not read.
CPV_ELEMENT = "analisis/materias_cpv"

#: How the BOE marks an SME awardee, without the closing period. It sits in an unlabelled pair of the awardee's
#: group. The source publishes no "no", so its absence is `None` and never `False`.
SME_PHRASE = "El adjudicatario es una PYME"


class NotAFormalization(IngestError):
    """The notice does not read as a formalization; a tender is the legitimate case.

    `notice_mode` is the stripped text or `None`. `says_no_award` is true only for `NON_AWARD_NOTICE_MODES`: whoever
    closes contracts on this signal needs that, because a missing or unknown mode states nothing."""

    def __init__(self, message: str, *, notice_mode: str | None) -> None:
        super().__init__(message)
        self.notice_mode = notice_mode

    @property
    def says_no_award(self) -> bool:
        return self.notice_mode in NON_AWARD_NOTICE_MODES


class QuarantinedContract(NamedTuple):
    """The notice awards something and was not understood."""

    document_id: str
    invariant: str
    detail: str
    partial: dict | None


class Contract(NamedTuple):
    """One lot of one notice for one awardee.

    The money is `award_amount`, so nobody adds it to a grant's `face_amount`. Procedure, type and CPV belong to the
    notice and repeat on every lot; `is_sme` belongs to the awardee and is `True` or `None`."""

    document_id: str
    lot: str | None
    awardee_raw: str
    awardee_nif: str | None
    award_amount: Decimal
    buyer_nif: str | None
    buyer_raw: str | None
    buyer_nuts: str | None
    department_code: str | None
    department_raw: str | None
    procedure_code: str | None
    procedure_raw: str | None
    contract_type_code: str | None
    contract_type_raw: str | None
    cpv_codes: tuple[str, ...] | None
    cpv_raw: str | None
    is_sme: bool | None
    row_hash: str


_PAIR = re.compile(r"<dt>\s*([\d.]+)\)?\s*([^<]*?):?\s*</dt>\s*<dd>([^<]*)</dd>")
#: The references an XML parser resolves. Not `html.unescape`, which also converts HTML entities. `[0-9]`, not `\d`.
_REFERENCE = re.compile(r"&(?:(amp|lt|gt|quot|apos)|#([0-9]+)|#x([0-9a-fA-F]+));")
_ENTITIES = {"amp": "&", "lt": "<", "gt": ">", "quot": '"', "apos": "'"}
#: The whole value and not a figure found inside it: searching would read `4 526,60 euros` as 526,60 and
#: `-4.526,60 euros` as positive.
_FACE_AMOUNT = re.compile(r"\s*([\d.]*\d,\d{2})\s*euros\.?\s*")
#: A readable CPV line. `[0-9]` and not `\d`, which accepts digits of other scripts.
_CPV_LINE = re.compile(r"([0-9]{8}) ")
_DEPARTMENT = re.compile(r'<departamento\s+codigo="([^"]*)"\s*>([^<]*)</departamento>')
#: A second-level block header (`12.1) Contrato X/1:`, `12.1) Lote 1:`): root, `N`, its kind and the rest. Its
#: `<dd>` holds a `<dl>`, so `_PAIR` misses it.
_HEADER = re.compile(r"<dt>\s*(\d+)\.(\d+)\)\s*(Contrato|Lote)\b([^<]*)</dt>")


def _unescape(text: str) -> str:
    """The text as an XML parser would give it, resolved once: `&amp;amp;` is `&amp;`.

    What a regex reads from the raw XML is still escaped, and `*_raw` must be what was published. `parse` has
    already rejected illegal references with `_illegal_reference`."""

    def resolve(m: re.Match[str]) -> str:
        if m.group(1):
            return _ENTITIES[m.group(1)]
        return chr(int(m.group(2)) if m.group(2) else int(m.group(3), 16))

    return _REFERENCE.sub(resolve, text)


def _illegal_reference(text: str) -> str | None:
    """The first numeric reference to a character XML forbids, or `None`.

    `ET.fromstring` does not see one inside CDATA or a comment, and `_unescape` would resolve it into a U+0000."""
    for m in _REFERENCE.finditer(text):
        try:
            ET.fromstring(f"<r>{m.group(0)}</r>")
        except ET.ParseError:
            return m.group(0)
    return None


def _pairs(text: str) -> Iterator[tuple[str, str, str]]:
    """`(key, label, value)` of each `<dt>`/`<dd>` pair, in order and unescaped."""
    for pair in _PAIR.finditer(text):
        yield _unescape(pair.group(1)), _unescape(pair.group(2)), _unescape(pair.group(3))


def _block(text: str, label: str) -> tuple[str, str] | None:
    """`(root, content)` of the `<dd>` after the `<dt>` with that label, or `None`.

    It counts depth: the block nests `<dd>`s, and a non-greedy match would close on the first inner one."""
    m = re.search(rf"<dt>\s*(\d+)\.\s*{re.escape(label)}[^<]*</dt>\s*<dd>", text)
    if m is None:
        return None
    depth = 1
    for closure in re.finditer(r"</?dd\b[^>]*>", text[m.end() :]):
        depth += -1 if closure.group(0).startswith("</") else 1
        if depth == 0:
            return m.group(1), text[m.end() : m.end() + closure.start()]
    return m.group(1), text[m.end() :]


def _contracting_authority(
    text: str,
) -> tuple[str | None, str | None, str | None, str | None, str | None]:
    """The buyer as `(nif, name, nuts, department_code, department)`.

    What the source did not publish is `None`, never `""`; a notice with no block gives five. The closing period
    of each `<dd>` is dropped. The department comes from the metadata, which the text block does not carry."""
    nif = name = nuts = None
    block = _block(text, CONTRACTING_AUTHORITY_LABEL)
    if block is not None:
        for _, label, value in _pairs(block[1]):
            label = label.strip()
            if label == NAME_FIELD:
                name = value.rstrip(".") or None
            elif NUTS_FIELD in label:
                nuts = value.strip().rstrip(".") or None
            elif "identificaci" in label.lower() and "fiscal" in label.lower():
                nif = value.strip().rstrip(".") or None
    m = _DEPARTMENT.search(text)
    if m is None:
        return nif, name, nuts, None, None
    return nif, name, nuts, _unescape(m.group(1)).strip() or None, _unescape(m.group(2)) or None


def _code_and_text(root: ET.Element, path: str) -> tuple[str | None, str | None]:
    """`(code, text)` of the `<analisis>` element at `path`, each `None` when missing or empty.

    The source writes `<procedimiento codigo=""/>` when it gives none, and a CHECK rejects the empty string. The text
    is not stripped. The code is not mapped to a closed list: its vocabulary is unknown."""
    element = root.find(path)
    if element is None:
        return None, None
    code = (element.get("codigo") or "").strip() or None
    return code, element.text or None


def _cpv(root: ET.Element) -> tuple[tuple[str, ...] | None, str | None]:
    """`(codes, text)` of `<materias_cpv>`.

    The codes are the eight digits that open each non-blank line, in order and with repeats. If any line lacks them
    the codes are `None` and the text is kept, so a partial list never passes for the whole one."""
    element = root.find(CPV_ELEMENT)
    text = "".join(element.itertext()) if element is not None else None
    if not text or not text.strip():
        return None, None
    lines = [line for line in text.split("\n") if line.strip()]
    readable = [_CPV_LINE.match(line) for line in lines]
    if not readable or any(m is None for m in readable):
        return None, text
    return tuple(m.group(1) for m in readable if m is not None), text


def _batch_of(key: str) -> str | None:
    """The lot of a key, or `None`: `12.1` is a field index, `12.1.1` is lot `"1"`."""
    fragments = key.split(".")
    return fragments[1] if len(fragments) >= 3 else None


def _lot_of_each_contract(root: str, block: str) -> dict[str, str]:
    """`{N: lot}` for a block without lots, where `root.N) Contrato <id>` entries with the same `<id>` share the lowest `N`.

    Otherwise one contract with two awardees would count twice. An empty `<id>` groups nothing. Returns `{}` when
    there are no second-level headers or any says `Lote`: then the lot comes from the key (`_batch_of`).
    Grouping is by identifier and not by amount, because two contracts can print the same figure."""
    headers = [
        (m.group(2), m.group(3), m.group(4).strip().removesuffix(":").strip())
        for m in _HEADER.finditer(block)
        if m.group(1) == root
    ]
    if not headers or any(kind != "Contrato" for _, kind, _ in headers):
        return {}
    first: dict[str, str] = {}
    for n, _, identifier in sorted(headers, key=lambda c: int(c[0])):
        if identifier:
            first.setdefault(identifier, n)
    return {n: first.get(identifier, n) for n, _, identifier in headers}


def _group(key: str) -> str:
    """The key without its last segment, the field index: `12.1.2.1` -> `"12.1.2"`, `12.1` -> `"12"`."""
    return ".".join(key.split(".")[:-1]) or key


def _segments(group_key: str) -> str:
    """What lies between the root and the field: `12.1.2` -> `"1.2"`, `12` -> `""`.

    Only these are shared by the awardee block and the value block; the root differs in each."""
    return ".".join(group_key.split(".")[1:])


def _contract_amount(
    segments: str, amounts: dict[str, Decimal | None]
) -> tuple[Decimal | None, str | None]:
    """`(amount, segments of the value used)` for one awardee; `amount` is `None` if the value is missing or unreadable.

    Its own group first. Failing that, an awardee inside a contract (`L.C`) takes the value of lot `L`, only when that
    lot has no value per contract: otherwise it would invent an amount. The lot comes from the segments and not from
    the contract's lot, which `_lot_of_each_contract` may have regrouped."""
    if segments in amounts:
        return amounts[segments], segments
    if "." not in segments:
        return None, None
    lot = segments.split(".")[0]
    if any(s.startswith(f"{lot}.") for s in amounts):
        return None, None
    if lot in amounts:
        return amounts[lot], lot
    return None, None


def _amount(value: str) -> Decimal | None:
    m = _FACE_AMOUNT.fullmatch(value)
    if m is None:
        return None
    try:
        return Decimal(m.group(1).replace(".", "").replace(",", "."))
    except InvalidOperation:
        return None


def _row_hash(fields: tuple) -> str:
    """sha256 of the normalised fields, to detect a parser change."""
    raw = "\x1f".join("" if c is None else str(c) for c in fields)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class _Awardee(NamedTuple):
    lot: str | None = None
    name: str = ""
    nif: str | None = None
    is_sme: bool | None = None


def _root_or_reason(text: str) -> ET.Element | str:
    """The XML root, or why it cannot be read."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return str(exc)
    illegal = _illegal_reference(text)
    return root if illegal is None else f"{illegal} is not an XML character"


def _require_formalization(text: str, document_id: str) -> None:
    """Raises `NotAFormalization` if the notice mode is another one or missing."""
    found = re.search(NOTICE_MODE_PATTERN, text)
    notice_mode = found.group(1).strip() if found else None
    if notice_mode != AWARDING_MODE:
        raise NotAFormalization(
            f"{document_id}: modalidad "
            f"{notice_mode if notice_mode is not None else 'missing'!r}, "
            f"not {AWARDING_MODE!r}",
            notice_mode=notice_mode,
        )


def _awardees(root: str, block: str) -> dict[str, _Awardee]:
    """The named awardees of the block, by key prefix.

    Name, NIF and the SME phrase share a key group, and the same prefix matches the awardee to its value."""
    contract_lot = _lot_of_each_contract(root, block)
    entries: dict[str, _Awardee] = {}
    for key, label, value in _pairs(block):
        label, value = label.strip(), value.strip()
        group_key = _group(key)
        lot = _batch_of(key)
        if lot is not None:
            lot = contract_lot.get(lot, lot)
        previous = entries.get(group_key, _Awardee(lot))
        if label == "Nombre":
            entries[group_key] = previous._replace(lot=lot, name=value.rstrip("."))
        elif "identificaci" in label.lower() and "fiscal" in label.lower():
            entries[group_key] = previous._replace(nif=value.rstrip(".") or None)
        elif not label and value.removesuffix(".") == SME_PHRASE:
            entries[group_key] = previous._replace(is_sme=True)
    return {group_key: awardee for group_key, awardee in entries.items() if awardee.name}


def _amounts(block: str) -> dict[str, Decimal | None]:
    """The value of each contract by its key segments, not by lot: a framework lot has one value per contract.

    An unreadable value goes in as `None`, so that contract does not take the lot's."""
    return {
        _segments(_group(key)): _amount(value)
        for key, label, value in _pairs(block)
        if FACE_AMOUNT_FIELD in label.lower()
    }


def parse(text: str, document_id: str) -> list[Contract] | QuarantinedContract:
    """The contracts of a notice, one per awardee and lot; the list is never empty.

    Raises `NotAFormalization` if the notice does not read as a formalization, and returns `QuarantinedContract`
    when it awards something that is not understood."""
    root = _root_or_reason(text)
    if isinstance(root, str):
        return QuarantinedContract(document_id, "unreadable_xml", root, None)
    _require_formalization(text, document_id)

    block = _block(text, AWARDEES_LABEL)
    if block is None:
        return QuarantinedContract(
            document_id,
            "no_awardees",
            f"it awards and has no {AWARDEES_LABEL!r} block",
            None,
        )
    awardees = _awardees(*block)
    if not awardees:
        return QuarantinedContract(
            document_id,
            "no_awardees",
            f"the {AWARDEES_LABEL!r} block has no 'Nombre'",
            None,
        )

    field_values = _block(text, VALUES_LABEL)
    if field_values is None:
        return QuarantinedContract(
            document_id,
            "no_amount",
            f"it awards and has no {VALUES_LABEL!r} block",
            {"awardees": len(awardees)},
        )
    amounts = _amounts(field_values[1])

    buyer = _contracting_authority(text)
    analysis = (
        *_code_and_text(root, PROCEDURE_ELEMENT),
        *_code_and_text(root, KIND_ELEMENT),
        *_cpv(root),
    )

    assigned = {
        group_key: _contract_amount(_segments(group_key), amounts)
        for group_key in awardees
    }
    # Values that match no awardee, counted for the quarantine's `partial`.
    without_awardee = len(set(amounts) - {used for _, used in assigned.values()})

    contracts = []
    ordered = sorted(awardees.items(), key=lambda ga: (ga[1].lot or "", ga[1].name))
    for group_key, (lot, name, nif, is_sme) in ordered:
        amount, used = assigned[group_key]
        if amount is None:
            value = (f"has no {FACE_AMOUNT_FIELD!r} value" if used is None
                     else f"has an unreadable {FACE_AMOUNT_FIELD!r} value")
            return QuarantinedContract(
                document_id,
                "no_amount",
                f"lot {lot!r} {value} for contract {group_key!r}",
                # Counts, never offer figures: those are not stored.
                {
                    "awardees": len(awardees),
                    "amounts": len(amounts),
                    "amounts_without_awardee": without_awardee,
                },
            )
        fields = (document_id, lot, name, nif, amount, *buyer, *analysis, is_sme)
        contracts.append(Contract(*fields, _row_hash(fields)))
    return contracts
