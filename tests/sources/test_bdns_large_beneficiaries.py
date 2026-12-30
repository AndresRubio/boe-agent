"""The `grandesbeneficiarios` aggregate of BDNS, per entity and year, offline against a fake server.

No figure of the real API is asserted here; `tests/sources/test_differential_filters.py` holds that."""

import json

import httpx
import pytest

from boe_agent.sources.bdns import (
    BASE,
    LARGE_BENEFICIARIES_ENDPOINT,
    NifFilterIgnored,
    IncompletePagination,
    EmptyWindow,
    count_large_beneficiaries,
    walk_large_beneficiaries,
    large_beneficiaries_url,
)
from boe_agent.network.client import Client

#: Nine fake rows with the four published fields and the NIF as first token of `beneficiario`. NIFs have the shape
#: of an organisation's and the names are invented, since a test file persists them.
POPULATION = [
    {
        "idPersona": 1000 + i,
        "ejercicio": fiscal_year,
        "beneficiario": f"{nif} FAKE ENTITY {i}",
        "ayudaETotal": 1000.0 * (i + 1),
    }
    for i, (nif, fiscal_year) in enumerate(
        [
            ("G11111111", 2024),
            ("G11111111", 2025),
            ("A22222222", 2024),
            ("A22222222", 2025),
            ("P33333333", 2025),
            ("B44444444", 2025),
            ("Q55555555", 2025),
            ("F66666666", 2026),
            ("E77777777", 2026),
        ]
    )
]


def _envelope(content: list[dict], total: int) -> bytes:
    """The paged envelope with the keys the source returns, so the reader is tested against more than it needs."""
    return json.dumps(
        {
            "advertencia": "Los datos ofrecidos están sometidos a correcciones",
            "content": content,
            "empty": not content,
            "first": True,
            "last": False,
            "number": 0,
            "numberOfElements": len(content),
            "pageable": {},
            "size": len(content),
            "sort": {},
            "totalElements": total,
            "totalPages": 1,
        }
    ).encode("utf-8")


def _server(pages: list[list[dict]], total: int, requested: list | None = None):
    """Serves `pages[n]` for `page=n`, always declaring `total`."""

    def handler(request: httpx.Request) -> httpx.Response:
        number = int(request.url.params["page"])
        if requested is not None:
            requested.append((number, int(request.url.params["pageSize"])))
        content = pages[number] if number < len(pages) else []
        return httpx.Response(
            200, content=_envelope(content, total), headers={"content-type": "application/json"}
        )

    return handler


def _client(handler) -> Client:
    return Client(transport=httpx.MockTransport(handler), retries=1)


def _walk(client, *, page_size=4, **filters) -> tuple[list[dict], dict]:
    received: list[dict] = []
    summary = walk_large_beneficiaries(
        client,
        page_size=page_size,
        on_receive=received.extend,
        **filters,
    )
    return received, summary


class TestTheUrlAndTheFields:
    def test_the_url_is_that_of_the_aggregate_endpoint(self):
        assert large_beneficiaries_url() == f"{BASE}{LARGE_BENEFICIARIES_ENDPOINT}"
        assert LARGE_BENEFICIARIES_ENDPOINT == "grandesbeneficiarios/busqueda"


class TestWalk:
    def test_the_full_walk_requests_each_page_once_and_in_order(self):
        requested: list = []
        pages = [POPULATION[0:4], POPULATION[4:8], POPULATION[8:9]]
        with _client(_server(pages, len(POPULATION), requested)) as c:
            received, summary = _walk(c, page_size=4)

        assert requested == [(0, 4), (1, 4), (2, 4)]
        assert received == POPULATION
        assert summary == {
            "pages": 3,
            "received": len(POPULATION),
            "total_elements": len(POPULATION),
        }

    def test_filters_travel_as_they_are_next_to_page_and_pagesize(self):
        """A misspelled parameter gives no error in this API, only the whole unfiltered table."""
        seen: dict = {}

        def handler(request):
            seen.update(dict(request.url.params))
            return httpx.Response(
                200,
                content=_envelope(POPULATION[:1], 1),
                headers={"content-type": "application/json"},
            )

        with _client(handler) as c:
            _walk(c, page_size=7, nifCif="G11111111")

        assert seen["nifCif"] == "G11111111"
        assert seen["page"] == "0"
        assert seen["pageSize"] == "7"

    def test_a_population_declared_empty_is_refused(self):
        """This endpoint is never empty. The refusal has to run before the stop condition, which a total of 0 satisfies."""
        with _client(_server([[]], 0)) as c:
            with pytest.raises(EmptyWindow):
                _walk(c)

    def test_a_total_that_changes_mid_walk_aborts(self):
        pages = [POPULATION[0:4], POPULATION[4:8]]

        def handler(request):
            number = int(request.url.params["page"])
            total = 9 if number == 0 else 8
            content = pages[number] if number < len(pages) else []
            return httpx.Response(
                200,
                content=_envelope(content, total),
                headers={"content-type": "application/json"},
            )

        with _client(handler) as c:
            with pytest.raises(IncompletePagination) as exc:
                _walk(c)
        assert "8" in str(exc.value) and "9" in str(exc.value)

    def test_the_same_page_over_and_over_is_not_a_complete_walk(self):
        """An ignored `page` serves page 0 again: the lengths add up to the total with two thirds unseen.

        With no `id` field, the key of a record is the whole row."""
        page_0 = POPULATION[0:3]

        def handler(request):
            return httpx.Response(
                200,
                content=_envelope(page_0, 9),
                headers={"content-type": "application/json"},
            )

        with _client(handler) as c:
            with pytest.raises(IncompletePagination) as exc:
                _walk(c, page_size=3)
        assert "same" in str(exc.value)
        # The page is unfiltered and its first row may be a natural person's, whom `idPersona` identifies in BDNS.
        assert str(page_0[0]["idPersona"]) not in str(exc.value)

    def test_an_aggregate_shifting_one_position_is_not_complete(self):
        """Between pages 0 and 1 one row is added in front and another removed: the lengths add up to 6 of 6."""
        before = POPULATION[0:6]
        new = {**POPULATION[8], "idPersona": 2000}
        after = [new, *POPULATION[0:3], *POPULATION[4:6]]  # without POPULATION[3]
        states = {0: before, 1: after}

        def handler(request):
            number = int(request.url.params["page"])
            size = int(request.url.params["pageSize"])
            source = states[min(number, 1)]
            return httpx.Response(
                200,
                content=_envelope(source[number * size : (number + 1) * size], 6),
                headers={"content-type": "application/json"},
            )

        delivered: list[list[dict]] = []
        with _client(handler) as c:
            with pytest.raises(IncompletePagination) as exc:
                walk_large_beneficiaries(
                    c, page_size=3, on_receive=delivered.append
                )
        assert "same record" in str(exc.value)
        # The repeating page is not delivered.
        assert delivered == [POPULATION[0:3]]
        # Nor is the key of the repeated row named.
        assert str(POPULATION[2]["idPersona"]) not in str(exc.value)

    def test_two_rows_of_the_same_entity_and_year_are_not_a_repeat(self):
        """`(idPersona, ejercicio)` was only measured unique within one year, so rows that differ are not the same record."""
        a = POPULATION[1]
        b = {**a, "beneficiario": a["beneficiario"] + " SL"}
        with _client(_server([[a], [b]], 2)) as c:
            received, summary = _walk(c, page_size=1)
        assert received == [a, b] and summary["received"] == 2

    def test_a_row_without_integer_idpersona_does_not_break_the_walk(self):
        """The key is the whole row; `commands/reconcile.py` handles a row without `idPersona`."""
        odd = {**POPULATION[2], "idPersona": None}
        with _client(_server([[POPULATION[0], odd]], 2)) as c:
            received, _ = _walk(c, page_size=2)
        assert received == [POPULATION[0], odd]

    def test_the_same_entity_in_different_years_is_not_a_repeat(self):
        three_years = [
            {**POPULATION[0], "ejercicio": 2024},
            {**POPULATION[0], "ejercicio": 2025},
            {**POPULATION[0], "ejercicio": 2026},
        ]
        with _client(_server([three_years[:2], three_years[2:]], 3)) as c:
            _, summary = _walk(c, page_size=2)
        assert summary["received"] == 3

    def test_an_empty_page_with_records_missing_aborts(self):
        """It must not close the aggregate with fewer rows than declared."""
        with _client(_server([POPULATION[0:4], []], 9)) as c:
            with pytest.raises(IncompletePagination) as exc:
                _walk(c)
        assert "empty" in str(exc.value)

    def test_receiving_more_than_declared_aborts_too(self):
        """A page may bring more rows than declared, as a server ignoring `pageSize` would."""
        with _client(_server([POPULATION], 5)) as c:
            with pytest.raises(IncompletePagination) as exc:
                _walk(c, page_size=5)
        assert "9" in str(exc.value) and "5" in str(exc.value)


class TestTheRequestedNifIsVerifiedOnEveryRow:
    """The filter is checked on every row of every download, which is what makes a fixture captured with `nifCif` reliable."""

    def test_a_row_with_another_nif_aborts_the_walk(self):
        foreign = dict(POPULATION[2])  # A22222222, not G11111111
        with _client(_server([[POPULATION[0], foreign]], 2)) as c:
            with pytest.raises(NifFilterIgnored) as exc:
                _walk(c, nifCif="G11111111")
        assert "G11111111" in str(exc.value)

    def test_the_walk_passes_with_the_requested_nif_on_every_row(self):
        """Positive control of the guard above."""
        rows = [POPULATION[0], POPULATION[1]]
        with _client(_server([rows], 2)) as c:
            received, _ = _walk(c, nifCif="G11111111")
        assert received == rows


class TestCount:
    def test_counts_with_pagesize_1_and_returns_total_elements(self):
        seen: dict = {}

        def handler(request):
            seen.update(dict(request.url.params))
            return httpx.Response(
                200,
                content=_envelope([POPULATION[0]], 148916),
                headers={"content-type": "application/json"},
            )

        with _client(handler) as c:
            assert count_large_beneficiaries(c, nifCif="G11111111") == 148916
        assert seen["pageSize"] == "1"
        assert seen["nifCif"] == "G11111111"

    def test_a_zero_is_a_legitimate_result_when_counting(self):
        """The differential test needs `nifCif=ZZZZZZZZZ` to return 0 without raising."""

        def handler(request):
            return httpx.Response(
                200,
                content=_envelope([], 0),
                headers={"content-type": "application/json"},
            )

        with _client(handler) as c:
            assert count_large_beneficiaries(c, nifCif="ZZZZZZZZZ") == 0
