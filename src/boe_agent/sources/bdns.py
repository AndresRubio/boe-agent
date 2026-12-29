"""The BDNS source (infosubvenciones.es): taxonomies, grant counts and the walks over its paged endpoints.

It knows URLs and response shapes; sockets and retries are `network/client.py`.

- BDNS silently drops parameters it does not know, so a misspelt filter returns the whole table with status 200.
  Filter names are forwarded as the caller writes them.
- An empty result is an error, not data.

See `docs/sources/bdns.md`."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from datetime import date
from typing import TYPE_CHECKING, NamedTuple

from boe_agent.domain.canonical import canonical_hash, serialize_canonical
from boe_agent.domain.errors import IngestError, InvalidResponse
from boe_agent.domain.mask import is_initial_mask

if TYPE_CHECKING:
    # Annotations only: importing `network.client` loads `httpx`, and some importers never use the network.
    from boe_agent.network.client import Client

BASE = "https://www.infosubvenciones.es/bdnstrans/api/"

#: BDNS endpoint of each taxonomy, keyed by the name of the table that stores it.
_TAXONOMY_ENDPOINTS = {
    "purposes": "finalidades",
    "instruments": "instrumentos",
    "activities": "actividades",
    "regions": "regiones",
    "beneficiary_types": "beneficiarios",
    "objectives": "objetivos",
    "regulations": "reglamentos",
    "sectors": "sectores",
}
TAXONOMIES = tuple(_TAXONOMY_ENDPOINTS)

#: The grants endpoint. Stored literally on every L0 row, so the constant and the data cannot diverge.
GRANTS_ENDPOINT = "concesiones/busqueda"


def taxonomy_url(name: str) -> str:
    """The URL of taxonomy `name`, one of `TAXONOMIES`.

    It does not include `vpd=GE`: whoever makes the request has to pass it in `params`."""
    if name not in TAXONOMIES:
        raise ValueError(f"unknown taxonomy: {name!r}; valid: {TAXONOMIES}")
    return f"{BASE}{_TAXONOMY_ENDPOINTS[name]}"


def fetch_taxonomy(client: Client, name: str) -> tuple[list[dict], str]:
    """`(records, effective_url)` of one taxonomy, which is a bare JSON array and not the paged envelope.

    Raises `InvalidResponse` on anything else and on an empty array: no taxonomy is legitimately empty.
    The effective URL is the provenance of the data."""
    url = taxonomy_url(name)
    data, effective_url = client.get_json_with_url(url, params={"vpd": "GE"})
    if not isinstance(data, list):
        raise InvalidResponse(
            f"expected a taxonomy array at {url}, "
            f"got {type(data).__name__}"
        )
    if not data:
        raise InvalidResponse(
            f"taxonomy '{name}' arrived empty from {url}; "
            f"none of the eight is legitimately empty"
        )
    return data, effective_url


def flatten_regions(tree: list[dict]) -> list[dict]:
    """The `regions` tree (several roots, nested under `children`) as `{id, descripcion, id_padre, nivel}`, depth first.

    Those keys stay in Spanish because `taxonomies.content_hash_of` hashes them: with other names every stored region
    would look modified. A repeated id, or a cycle, raises `ValueError`."""
    flat: list[dict] = []
    seen: set = set()

    def visit(node: dict, parent_id: int | None, level: int) -> None:
        id_ = node["id"]
        if id_ in seen:
            raise ValueError(f"repeated id or cycle in the region tree: {id_}")
        seen.add(id_)
        flat.append(
            {
                "id": id_,
                "descripcion": node["descripcion"],
                "id_padre": parent_id,
                "nivel": level,
            }
        )
        for child in node.get("children", []):
            visit(child, id_, level + 1)

    for root in tree:
        visit(root, None, 0)

    return flat


def count_grants(client: Client, **filters) -> int:
    """How many grants match `filters`, forwarded as written (e.g. `finalidad=12`, `fechaDesde="01/01/2025"`).

    `page` and `pageSize` go last so that they win over a filter using those names by mistake."""
    url = f"{BASE}concesiones/busqueda"
    params = {**filters, "page": 0, "pageSize": 1}
    return client.total_elements(url, params=params)


def count_day(client: Client, day: date) -> int:
    """How many grants BDNS declares for `day`.

    It takes a `date` because BDNS does not validate dates: `32/13/2025` rolls forward and answers 200 with the
    count of another day."""
    date_value = _bdns_date(day)
    return count_grants(client, fechaDesde=date_value, fechaHasta=date_value)


# --------------------------------------------------- grandesbeneficiarios


#: The aggregate by (entity, year), stored literally on any row that cites it.
LARGE_BENEFICIARIES_ENDPOINT = "grandesbeneficiarios/busqueda"

# Its records hold `ayudaETotal`, `beneficiario`, `ejercicio` and `idPersona`. There is no NIF field: it is the
# first token of `beneficiario`, as in `concesiones/busqueda`.


class NifFilterIgnored(IngestError):
    """`nifCif` was asked for and a row does not carry it as its first token: the filter is not being applied.

    The response would still look valid, so the whole aggregate would be stored under one entity's name."""


def large_beneficiaries_url() -> str:
    return f"{BASE}{LARGE_BENEFICIARIES_ENDPOINT}"


def count_large_beneficiaries(client: Client, **filters) -> int:
    """How many `grandesbeneficiarios` rows match `filters`.

    Zero is legitimate here, and only here: a made-up `nifCif` must give 0 and not the whole table."""
    params = {**filters, "page": 0, "pageSize": 1}
    return client.total_elements(large_beneficiaries_url(), params=params)


def _stable_total(
    total: int | None, declared: int, *, who: str, unit: str, number: int
) -> int:
    """The total `who` declares, or `IncompletePagination` if page `number` declares another one."""
    if total is None or declared == total:
        return declared
    raise IncompletePagination(
        f"{who} declared {total} {unit} at the start and "
        f"{declared} on page {number}: it changed while it was being paged, "
        f"so the sum received cannot be compared with any total"
    )


def walk_large_beneficiaries(
    client: Client,
    *,
    page_size: int,
    on_receive: Callable[[list[dict]], None],
    **filters,
) -> dict:
    """Walks `grandesbeneficiarios` page by page, calling `on_receive(rows)`, and returns `pages`, `received` and
    `total_elements`.

    Raises `EmptyWindow` on a declared 0, `IncompletePagination`, `NifFilterIgnored`, `InvalidResponse`, `ValueError`
    if `page_size < 1`, and the errors of `Client.get_json_with_url`. The endpoint has no `id`, so the whole row is
    the key that spots a repeat. It is not a generator, so a `break` cannot skip the final checks."""
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, not {page_size}")

    requested_nif = filters.get("nifCif")
    base_url = large_beneficiaries_url()
    number = 0
    total: int | None = None
    received = 0
    pages = 0
    #: Every row received in this pass, whole (`_whole_key`).
    seen: set[str] = set()

    while True:
        envelope, url = client.get_json_with_url(
            base_url,
            params={**filters, "page": number, "pageSize": page_size},
            requires_caveat=True,
        )
        content, declared_total = _read_envelope(envelope, url)

        # First: with a total of 0, the `received >= total` below holds on the first round and this is never reached.
        if declared_total == 0:
            raise EmptyWindow(
                f"the source declares 0 rows for {url}: an empty result "
                f"is an error state, not data. To ask for a count that can "
                f"legitimately be 0 there is "
                f"count_large_beneficiaries"
            )

        total = _stable_total(
            total, declared_total, who="grandesbeneficiarios", unit="rows", number=number
        )

        if content:
            _without_duplicates(
                seen,
                map(_whole_key, content),
                number=number,
                location=base_url,
                total=total,
            )
            pages += 1

            if requested_nif is not None:
                _verify_nif(content, requested_nif, number, url)

            received += len(content)
            on_receive(content)

        if received >= total:
            break
        if not content:
            raise IncompletePagination(
                f"page {number} of {url} arrived empty with "
                f"{total - received} of the {total} declared rows still missing"
            )
        number += 1

    if received != total:
        raise IncompletePagination(
            f"{received} rows were received from {base_url} for a "
            f"totalElements of {total}"
        )

    return {
        "pages": pages,
        "received": received,
        "total_elements": total,
    }


def _whole_key(record: dict) -> str:
    """The whole record in canonical form, for records with no other key.

    A repeated record arrives byte for byte; two that differ at all are two records."""
    return serialize_canonical([record])


def _without_duplicates[C: Hashable](
    seen: set[C], keys: Iterable[C], *, number: int, location: str, total: int
) -> None:
    """Adds the page's `keys` to `seen` and raises `IncompletePagination` if one was there, before `on_receive`.

    The message carries no key: the page is unfiltered, the record may be a natural person's and the text ends up
    in `daily_counts.error_action`."""
    for key in keys:
        if key in seen:
            raise IncompletePagination(
                f"page {number} of {location} carries a record that had "
                f"already arrived in this pass, the same record twice: "
                f"either the same page comes back again and again, or the "
                f"set shifted while it was being paged (one added and one "
                f"removed with the total unchanged). The sum of the lengths "
                f"would still reach {total} with half of it unseen"
            )
        seen.add(key)


def _verify_nif(content: list[dict], nif: str, number: int, url: str) -> None:
    """Every row must carry `nif` as the first token of its `beneficiario`, or `NifFilterIgnored` is raised.

    The raw token is compared, without a NIF pattern: the question is whether the server applied the filter."""
    expected = nif.strip().upper()
    for row in content:
        beneficiary = row.get("beneficiario")
        if not isinstance(beneficiary, str):
            raise NifFilterIgnored(
                f"page {number} of {url} carries a row without a readable "
                f"'beneficiario', so it cannot be checked that the filter "
                f"nifCif={expected} was applied"
            )
        first_token = beneficiary.split()[:1]
        if first_token != [expected]:
            raise NifFilterIgnored(
                f"page {number} of {url} carries a row whose first token "
                f"is not {expected}: the nifCif filter is not being applied"
            )


class EmptyWindow(IngestError):
    """The source declares `totalElements: 0` for the window.

    With status 200 that cannot be told from a failed source, and `0 >= 0` would end the walk with a healthy look.
    A day that really has no grants has to be recorded explicitly."""


class MissingBeneficiary(IngestError):
    """A record has no readable `beneficiario`, so whether it is a natural person cannot be decided.

    It fails closed: with a default, a renamed field would let every person through."""


class DateFilterIgnored(IngestError):
    """A record's `fechaConcesion` is missing or is not the day asked for.

    Dropped date parameters would store millions of historical records under one day."""


class IncompletePagination(IngestError):
    """The day cannot be claimed complete.

    Four guards: the sum does not match `totalElements`, a page arrives empty with records left, `totalElements`
    changes during the walk, or a record arrives twice in one pass."""


class Resumption(NamedTuple):
    """What a walk needs to continue a day already started; `db.redacted_pages` computes it.

    `control_page` is the last stored page, asked for again. `content_hash` and `discarded` are its own,
    `total_elements` is what the stored pages declared and `received_before` what the pages before it delivered."""

    control_page: int
    received_before: int
    total_elements: int
    content_hash: str
    discarded: int


def _control_matches(
    resumption: Resumption, content: list[dict], declared_total: int
) -> bool:
    """Whether the control page is still the stored one and the window declares the same total.

    Each check sees what the other misses: growth at the end moves only the total, a reordering only the content."""
    if declared_total != resumption.total_elements:
        return False
    survivors, discarded = filter_natural_persons(content)
    return (
        discarded == resumption.discarded
        and canonical_hash(serialize_canonical(survivors))
        == resumption.content_hash
    )


class GrantsPage(NamedTuple):
    """One filtered page, ready for L0.

    `page_size` is part of its identity. Completeness is measured on `received`, the records the response carried;
    L0 holds `records`, those that survive the filter."""

    number: int
    page_size: int
    records: list[dict]
    discarded: int
    received: int
    total_elements: int
    url: str


def grants_url() -> str:
    return f"{BASE}{GRANTS_ENDPOINT}"


def _bdns_date(day: date) -> str:
    """`day` as dd/mm/yyyy, converted in this one place.

    ISO fails with status 400, but day and month swapped answer 200 with the records of another day."""
    return day.strftime("%d/%m/%Y")


def is_natural_person(record: dict) -> bool:
    """Whether `record` is a grant to a natural person: its `beneficiario` starts with the mask.

    The test is `domain.mask.is_initial_mask`, shared with the parser and the store so they cannot disagree.
    Raises `MissingBeneficiary` when the field is missing or not text."""
    beneficiary = record.get("beneficiario")
    if not isinstance(beneficiary, str):
        raise MissingBeneficiary(
            f"a grant record has no readable 'beneficiario' "
            f"(it is {type(beneficiary).__name__}), so whether it is a "
            f"natural person cannot be decided; no default is accepted"
        )
    return is_initial_mask(beneficiary)


def filter_natural_persons(records: list[dict]) -> tuple[list[dict], int]:
    """`(organisations, discarded count)`, keeping the arrival order.

    Position within the page is part of what is stored: reordering would change the hash."""
    survivors = [r for r in records if not is_natural_person(r)]
    return survivors, len(records) - len(survivors)


def _read_envelope(envelope: object, url: str) -> tuple[list, int]:
    """`(content, totalElements)`, raising `InvalidResponse` so that no `KeyError` escapes. The client has already
    checked `advertencia`."""
    if not isinstance(envelope, dict):
        raise InvalidResponse(
            f"expected the paged envelope at {url}, got "
            f"{type(envelope).__name__}"
        )
    content = envelope.get("content")
    if not isinstance(content, list):
        raise InvalidResponse(f"'content' is missing or not an array at {url}")
    total = envelope.get("totalElements")
    if not isinstance(total, int) or isinstance(total, bool):
        raise InvalidResponse(f"'totalElements' missing or not an integer at {url}")
    return content, total


def _verify_day(content: list[dict], iso_day: str, number: int, url: str) -> None:
    """Every record must be of the day asked for, or `DateFilterIgnored` is raised."""
    for record in content:
        date_value = record.get("fechaConcesion")
        if date_value != iso_day:
            raise DateFilterIgnored(
                f"page {number} of {url} carries a record with "
                f"fechaConcesion {date_value!r} when {iso_day!r} was asked for: "
                f"the date filter is not being applied"
            )


def _grant_key(record: dict) -> int | str:
    """The record's integer `id`, or the whole record when it has none.

    A record without `id` is not refused here: the projection quarantines it on its own."""
    id_ = grant_id_of(record)
    return _whole_key(record) if id_ is None else id_


def grant_id_of(record: dict) -> int | None:
    """The record's `id` if it is an integer, else `None`.

    `True` and `2.0` do not count, although Python equals them to 1 and 2: the parser rejects them too."""
    id_ = record.get("id")
    if isinstance(id_, int) and not isinstance(id_, bool):
        return id_
    return None


def _request_day_page(
    client: Client, day: date, *, number: int, page_size: int
) -> tuple[list[dict], int, str]:
    """One page of `day`: records, declared total and URL. Raises `EmptyWindow` on a declared 0."""
    date_value = _bdns_date(day)
    envelope, url = client.get_json_with_url(
        grants_url(),
        params={
            "page": number,
            "pageSize": page_size,
            "fechaDesde": date_value,
            "fechaHasta": date_value,
        },
        requires_caveat=True,
    )
    content, declared_total = _read_envelope(envelope, url)
    # Here and not after the walk: with a total of 0 everything counts as received on the first round.
    if declared_total == 0:
        raise EmptyWindow(
            f"the source declares 0 records for the window {day.isoformat()} at "
            f"{url}: an empty result is an error state, not data. "
            f"If the day is legitimately empty, confirm it "
            f"against the source by hand; it is not accepted silently"
        )
    return content, declared_total, url


def _walk_from(
    client: Client,
    *,
    day: date,
    page_size: int,
    on_receive: Callable[[GrantsPage], None],
    resumption: Resumption | None,
) -> dict | None:
    """`walk_day` from the control page of `resumption`, or from page 0.

    Returns the summary, or `None` without calling `on_receive` if the control page no longer matches what is stored."""
    iso_day = day.isoformat()
    from_page = 0 if resumption is None else resumption.control_page
    #: What the pages before the control page delivered; it counts in the final comparison.
    received_before = 0 if resumption is None else resumption.received_before

    number = from_page
    total: int | None = None
    received = 0
    records = 0
    discarded = 0
    pages = 0
    #: The key of every record received in this pass (`_grant_key`).
    seen: set[int | str] = set()

    while True:
        content, declared_total, url = _request_day_page(
            client, day, number=number, page_size=page_size
        )
        if resumption is not None and number == from_page:
            if not _control_matches(resumption, content, declared_total):
                return None

        total = _stable_total(
            total, declared_total, who=f"day {iso_day}", unit="records", number=number
        )

        if content:
            _without_duplicates(
                seen,
                map(_grant_key, content),
                number=number,
                location=iso_day,
                total=total,
            )
            pages += 1

            _verify_day(content, iso_day, number, url)

            survivors, page_discards = filter_natural_persons(content)
            received += len(content)
            records += len(survivors)
            discarded += page_discards
            on_receive(
                GrantsPage(
                    number=number,
                    page_size=page_size,
                    records=survivors,
                    discarded=page_discards,
                    received=len(content),
                    total_elements=total,
                    url=url,
                )
            )

        # Against the whole window: with `received` alone, a walk resumed at page 200 would call the day complete.
        if received_before + received >= total:
            break
        if not content:
            raise IncompletePagination(
                f"page {number} of {iso_day} arrived empty with "
                f"{total - received_before - received} of the {total} "
                f"declared records still missing"
            )
        number += 1

    if received_before + received != total:
        raise IncompletePagination(
            f"{received_before + received} records were received for day {iso_day} "
            f"({received} in this pass from page "
            f"{from_page}) for a totalElements of {total}"
        )

    return {
        "pages": pages,
        "from_page": from_page,
        "received": received,
        "records": records,
        "discarded": discarded,
        "total_elements": total,
    }


def walk_day(
    client: Client,
    *,
    day: date,
    page_size: int,
    on_receive: Callable[[GrantsPage], None],
    resumption: "Resumption | None" = None,
) -> dict:
    """Walks `concesiones/busqueda` for one day, calling `on_receive(page)`; returns `pages`, `from_page`, `received`,
    `records`, `discarded` and `total_elements`. The first four count this pass only.

    A `Resumption` that does not match is dropped and the day walked from page 0. Changes inside earlier pages that
    keep the counts are invisible to a resumed walk. Raises `EmptyWindow`, `IncompletePagination`,
    `DateFilterIgnored`, `MissingBeneficiary`, `InvalidResponse`, `ValueError` and the client's errors."""
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, not {page_size}")

    if resumption is not None:
        summary = _walk_from(
            client, day=day, page_size=page_size, on_receive=on_receive, resumption=resumption
        )
        if summary is not None:
            return summary
    whole = _walk_from(
        client, day=day, page_size=page_size, on_receive=on_receive, resumption=None
    )
    assert whole is not None  # without a control page there is nothing to abandon
    return whole
