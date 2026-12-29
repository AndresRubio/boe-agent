"""What the project knows about the BOE: URLs, response shapes and when a 404 is an expected absence.

No sockets or retries (`network/client.py`) and nothing inside a notice (`parsing/`).

- An empty result is an error: a 5A section that is present and empty, or a department without items, is refused.
- A node with several children arrives as a list and with one child as a bare object.

See `docs/sources/boe.md`."""

import xml.etree.ElementTree as ET
from datetime import date

from boe_agent.domain.errors import IngestError

#: The BOE section of contract notices.
PROCUREMENT_SECTION = "5A"

OPEN_DATA_BASE = "https://www.boe.es/datosabiertos/api/boe/sumario"
XML_BASE = "https://www.boe.es/diario_boe/xml.php"

#: The root of a notice. The BOE error envelope uses `response`.
DOCUMENT_ROOT = "documento"

#: `date.weekday()`: Sunday is 6.
SUNDAY = 6


class NoSection5A(IngestError):
    """The summary is well formed and has no section 5A: an edition with no contract notices.

    It is legitimate, and still an exception because an empty result is an error. The caller counts the day complete."""


class UnreadableSummary(IngestError):
    """The summary has a shape this project does not know.

    It is apart from `NoSection5A` so that "nothing to contract was published" and "our walk is broken" differ."""


def _as_list(value) -> list:
    """A summary node as a list.

    The BOE emits a bare object for a single child, and iterating it would walk its keys in silence."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _department_items(department: dict) -> list:
    """The items of a 5A department, under `item` or under an intermediate `texto` level.

    Any other shape, or no item, raises `UnreadableSummary`: a silent `.get` would lose notices on a mixed day."""
    keys = sorted(department)
    if department.get("item") is not None:
        items = _as_list(department["item"])
    elif department.get("texto") is not None:
        items = []
        for text in _as_list(department["texto"]):
            if not isinstance(text, dict) or text.get("item") is None:
                raise UnreadableSummary(
                    "a `texto` of a 5A department has no `item`: "
                    f"keys {sorted(text) if isinstance(text, dict) else text!r}"
                )
            items.extend(_as_list(text["item"]))
    else:
        raise UnreadableSummary(
            "a 5A department has neither `item` nor `texto`: "
            f"keys {keys}"
        )
    if not items:
        raise UnreadableSummary(
            f"a 5A department yields no item: keys {keys}"
        )
    return items


def _sections_5a(daily: list) -> list[dict]:
    """The contract sections of each `diario` in the summary."""
    return [
        section
        for day in daily
        for section in _as_list(day.get("seccion"))
        if section.get("codigo") == PROCUREMENT_SECTION
    ]


def _identifier(item: object) -> str:
    ident = item.get("identificador") if isinstance(item, dict) else None
    if not ident:
        raise UnreadableSummary(f"a 5A item has no identificador: {item!r}")
    return ident


def identifiers_5a(summary_doc: dict) -> list[str]:
    """The notice identifiers of section 5A, in summary order."""
    try:
        daily = _as_list(summary_doc["data"]["sumario"]["diario"])
    except (KeyError, TypeError) as exc:
        raise UnreadableSummary(f"the summary does not have the expected shape: {exc}") from exc
    if not daily:
        raise UnreadableSummary("the summary has no diario")

    sections = _sections_5a(daily)
    identifiers = [
        _identifier(item)
        for section in sections
        for department in _as_list(section.get("departamento"))
        for item in _department_items(department)
    ]

    # Test that the section exists, not that the list is empty: they are different facts.
    if not sections:
        raise NoSection5A(
            "the summary has no section 5A: a published day with no contract "
            "notices (measured on 2025-01-01)"
        )
    if not identifiers:
        raise UnreadableSummary(
            "section 5A exists and yields no identifier: a 5A that is present "
            "and empty is not a quiet day, it is an unknown shape"
        )
    return identifiers


def identifier_of_summary(summary_doc: dict) -> str:
    """The summary's own identifier, e.g. `BOE-S-2025-61`."""
    try:
        daily = _as_list(summary_doc["data"]["sumario"]["diario"])
        return daily[0]["sumario_diario"]["identificador"]
    except (KeyError, IndexError, TypeError) as exc:
        raise UnreadableSummary(f"the summary does not declare its identifier: {exc}") from exc


class UnexpectedDocument(IngestError):
    """What was downloaded is not a notice.

    The BOE error envelope is well formed XML with status 200, so it passes every check of the HTTP client."""


def summary_url(day: date) -> str:
    """The URL of a day's summary. It takes a `date`, never a string."""
    return f"{OPEN_DATA_BASE}/{day.strftime('%Y%m%d')}"


def notice_url(identifier: str) -> str:
    return f"{XML_BASE}?id={identifier}"


def is_missing_edition(day: date) -> bool:
    """Whether a 404 on `day` is an expected absence.

    The request is always made, or a special Sunday edition would never be fetched. Widening this would turn a BOE
    outage into an empty day."""
    return day.weekday() == SUNDAY


def require_document(text: str, identifier: str) -> None:
    """Raises if `text` is not a BOE notice."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise UnexpectedDocument(f"{identifier}: the body is not XML: {exc}") from exc
    if root.tag != DOCUMENT_ROOT:
        raise UnexpectedDocument(
            f"{identifier}: the root is <{root.tag}>, not <{DOCUMENT_ROOT}>"
        )
