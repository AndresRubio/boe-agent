"""BDNS source: taxonomies, counts and walking a day of grants, offline."""

import json
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from tests.support import grants_server
# The measured body lives in one place, next to the ladder that stops it.
from tests.network.test_client import MAINTENANCE_BODY
from boe_agent.domain.canonical import canonical_hash, serialize_canonical
from boe_agent.sources.bdns import (
    BASE,
    MissingBeneficiary,
    IncompletePagination,
    Resumption,
    EmptyWindow,
    flatten_regions,
    count_grants,
    count_day,
    is_natural_person,
    filter_natural_persons,
    grant_id_of,
    walk_day,
    fetch_taxonomy,
    grants_url,
    taxonomy_url,
)
from boe_agent.network.client import Client, InvalidResponse

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def load_fixture(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_bytes().decode("utf-8"))


@contextmanager
def client_with(handler):
    """A test client over a MockTransport, closed on leaving the block."""
    client = Client(transport=httpx.MockTransport(handler), retries=1)
    try:
        yield client
    finally:
        client.close()


def _collect_expected_ids(tree: list[dict]) -> set:
    """The ids of the raw tree, walked without `flatten_regions` so that it is not its own oracle."""
    expected_ids: set = set()

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            expected_ids.add(node["id"])
            walk(node.get("children", []))

    walk(tree)
    return expected_ids


class TestTaxonomyUrl:
    def test_url_of_a_known_taxonomy(self):
        assert taxonomy_url("purposes") == f"{BASE}finalidades"
        assert taxonomy_url("regions") == f"{BASE}regiones"

    def test_an_invented_taxonomy_raises_value_error(self):
        with pytest.raises(ValueError):
            taxonomy_url("invented")


class TestFetchTaxonomy:
    """The eight real taxonomies go through `fetch_taxonomy` in `tests/db/test_taxonomies.py::TestLoadAll`."""

    def test_returns_the_effective_url_actually_requested(self):
        """The stored provenance has to reproduce the download, and without `vpd` the endpoint answers 400."""
        body = b'[{"id":1,"descripcion":"X"}]'
        with client_with(lambda r: httpx.Response(200, content=body)) as c:
            data, url = fetch_taxonomy(c, "purposes")

        assert data == [{"id": 1, "descripcion": "X"}]
        assert url.startswith(taxonomy_url("purposes"))
        assert "vpd=GE" in url

    def test_requests_vpd_ge_as_a_parameter(self):
        """The endpoint serves several verticals; GE is grants."""
        seen = {}

        def handler(request):
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, content=b'[{"id":1,"descripcion":"X"}]')

        with client_with(handler) as c:
            fetch_taxonomy(c, "purposes")
        assert seen["params"] == {"vpd": "GE"}

    @pytest.mark.parametrize(
        "body", [b"[]", b'{"content":[],"totalElements":0}'], ids=["empty array", "paged envelope"]
    )
    def test_anything_but_a_filled_array_is_an_invalid_response(self, body):
        # None of the eight taxonomies is legitimately empty.
        with client_with(lambda r: httpx.Response(200, content=body)) as c:
            with pytest.raises(InvalidResponse):
                fetch_taxonomy(c, "purposes")


class TestFlattenRegions:
    def test_hand_made_two_level_tree(self):
        tree = [
            {
                "id": 1,
                "descripcion": "ES - ESPAÑA",
                "children": [
                    {"id": 2, "descripcion": "NORTH", "children": []},
                    {"id": 3, "descripcion": "SOUTH", "children": []},
                ],
            }
        ]
        assert flatten_regions(tree) == [
            {"id": 1, "descripcion": "ES - ESPAÑA", "id_padre": None, "nivel": 0},
            {"id": 2, "descripcion": "NORTH", "id_padre": 1, "nivel": 1},
            {"id": 3, "descripcion": "SOUTH", "id_padre": 1, "nivel": 1},
        ]

    def test_real_tree_yields_each_node_once(self):
        """"No duplicates" and "every parent present" hold for a truncated tree too, so the count and the set are exact."""
        tree = load_fixture("regions")
        flat = flatten_regions(tree)

        expected_ids = _collect_expected_ids(tree)
        ids = [n["id"] for n in flat]

        # The exact count and set, against an oracle that does not go through the function under test.
        assert len(flat) == 153
        assert len(ids) == len(set(ids)), "each id must appear once"
        assert set(ids) == expected_ids, "the set of ids must be that of the raw tree"

        present = set(ids)
        for node in flat:
            if node["id_padre"] is not None:
                assert node["id_padre"] in present

        roots = [n for n in flat if n["id_padre"] is None]
        assert len(roots) == 30, "Spain and the other country level roots"
        assert all(r["nivel"] == 0 for r in roots)

        # The real depth of four levels is reached.
        assert max(n["nivel"] for n in flat) == 3

        # Parentage below level 1 with a known id: ES211 is a child of ES21 (id 13).
        by_id = {n["id"]: n for n in flat}
        assert by_id[14]["descripcion"] == "ES211 - Araba/Álava"
        assert by_id[14]["id_padre"] == 13
        assert by_id[13]["descripcion"] == "ES21 - PAIS VASCO"
        assert by_id[13]["nivel"] == 2

    def test_an_id_repeated_in_different_branches_raises(self):
        tree = [
            {
                "id": 1,
                "descripcion": "A",
                "children": [{"id": 2, "descripcion": "B", "children": []}],
            },
            {"id": 2, "descripcion": "B again", "children": []},
        ]
        with pytest.raises(ValueError):
            flatten_regions(tree)

    def test_a_cycle_raises_instead_of_hanging(self):
        node_a: dict = {"id": 1, "descripcion": "A", "children": []}
        node_b = {"id": 2, "descripcion": "B", "children": [node_a]}
        node_a["children"].append(node_b)  # cycle: A -> B -> A
        with pytest.raises(ValueError):
            flatten_regions([node_a])


class TestCountGrants:
    def test_requests_page_0_pagesize_1_and_forwards_filters_verbatim(self):
        seen = {}

        def handler(request):
            seen["path"] = request.url.path
            seen["params"] = dict(request.url.params)
            body = b'{"content":[],"totalElements":42,"advertencia":"x"}'
            return httpx.Response(200, content=body)

        with client_with(handler) as c:
            total = count_grants(
                c, finalidad=12, fechaDesde="01/01/2025", fechaHasta="31/12/2025"
            )

        assert total == 42
        assert seen["path"] == "/bdnstrans/api/concesiones/busqueda"
        assert seen["params"]["page"] == "0"
        assert seen["params"]["pageSize"] == "1"
        assert seen["params"]["finalidad"] == "12"
        assert seen["params"]["fechaDesde"] == "01/01/2025"
        assert seen["params"]["fechaHasta"] == "31/12/2025"

    def test_without_filters_only_requests_page_and_pagesize(self):
        seen = {}

        def handler(request):
            seen["params"] = dict(request.url.params)
            body = b'{"content":[],"totalElements":100,"advertencia":"x"}'
            return httpx.Response(200, content=body)

        with client_with(handler) as c:
            count_grants(c)
        assert seen["params"] == {"page": "0", "pageSize": "1"}

    def test_a_filter_cannot_override_page_or_pagesize(self):
        """A caller's `pageSize` must not turn a count into a page of rows."""
        seen = {}

        def handler(request):
            seen["params"] = dict(request.url.params)
            body = b'{"content":[],"totalElements":1,"advertencia":"x"}'
            return httpx.Response(200, content=body)

        with client_with(handler) as c:
            count_grants(c, pageSize=100, page=5)

        assert seen["params"]["page"] == "0"
        assert seen["params"]["pageSize"] == "1"


class TestCountDay:
    """`count_day` formats the date itself. BDNS answers an impossible date with rows of another day."""

    def test_requests_the_day_in_dd_mm_yyyy_as_a_closed_window(self):
        """The date travels as dd/mm/yyyy and the window is one closed day."""
        seen = {}

        def handler(request):
            seen["params"] = dict(request.url.params)
            body = b'{"content":[],"totalElements":7,"advertencia":"x"}'
            return httpx.Response(200, content=body)

        with client_with(handler) as c:
            total = count_day(c, grants_server.DAY)

        assert total == 7
        assert seen["params"]["fechaDesde"] == grants_server.BDNS_DAY
        assert seen["params"]["fechaHasta"] == grants_server.BDNS_DAY
        assert seen["params"]["fechaDesde"] == seen["params"]["fechaHasta"]
        # It delegates to `count_grants`: the same single page of size 1.
        assert seen["params"]["page"] == "0"
        assert seen["params"]["pageSize"] == "1"


class TestIsNaturalPerson:
    """The BDNS scope rule: a `beneficiario` starting with `*` is a natural person and is never persisted.

    See docs/scope-and-privacy.md. It fails closed."""

    @pytest.mark.parametrize(
        ("beneficiary", "is_person"),
        [
            ("****0347* FELIPE X", True),
            # BDNS pads other fields with spaces, so a padded mask must still count as one.
            ("  ****0347* FELIPE X", True),
            ("J44511038 AGROGANADERIA SCP", False),
        ],
        ids=["masked", "space before the mask", "organisation"],
    )
    def test_the_mask_says_who_is_a_natural_person(self, beneficiary, is_person):
        assert is_natural_person({"beneficiario": beneficiary}) is is_person

    @pytest.mark.parametrize(
        "record",
        [{"id": 1, "importe": 10.0}, {"beneficiario": None}, {"beneficiario": 12345}],
        ids=["no key", "null", "not text"],
    )
    def test_an_unreadable_beneficiary_raises_instead_of_keeping(self, record):
        # If the API renamed the field, every natural person of the day would reach the disk.
        with pytest.raises(MissingBeneficiary):
            is_natural_person(record)


class TestFilterNaturalPersons:
    def test_returns_survivors_and_counts_discards_keeping_order(self):
        records = [
            {"beneficiario": "A1 ORG ONE"},
            {"beneficiario": "*** PERSON"},
            {"beneficiario": "B2 ORG TWO"},
            {"beneficiario": "*** ANOTHER PERSON"},
        ]

        survivors, discarded = filter_natural_persons(records)

        assert discarded == 2
        assert survivors == [
            {"beneficiario": "A1 ORG ONE"},
            {"beneficiario": "B2 ORG TWO"},
        ]

    def test_the_sum_always_adds_up(self):
        records = grants_server.day_records()
        survivors, discarded = filter_natural_persons(records)
        assert len(survivors) == grants_server.ORGANISATIONS
        assert discarded == grants_server.NATURAL_PERSONS
        assert len(survivors) + discarded == len(records)


def _walk(client, *, page_size, day=None, resumption=None):
    """The pages `walk_day` delivers, and its summary."""
    pages: list = []
    summary = walk_day(
        client,
        day=day if day is not None else grants_server.DAY,
        page_size=page_size,
        on_receive=pages.append,
        resumption=resumption,
    )
    return pages, summary


class TestWalkDay:
    """The `content` lengths of all pages add up to `totalElements`.

    The rejections of another day's record and of an ignored `page` are also in
    `tests/bdd/features/workflows/the-day-asked-for-is-the-day-received.feature`."""

    def test_the_whole_day_in_three_pages_of_200(self):
        requested: list = []
        with client_with(grants_server.server(requested=requested)) as c:
            pages, summary = _walk(c, page_size=200)

        # Each page once and in order: repeating page 0 would add up to 600 too.
        assert requested == [(0, 200), (1, 200), (2, 200)]
        assert [p.number for p in pages] == [0, 1, 2]
        assert [p.received for p in pages] == [200, 200, 200]
        assert sum(p.received for p in pages) == grants_server.TOTAL
        assert all(p.total_elements == grants_server.TOTAL for p in pages)
        assert tuple(p.discarded for p in pages) == (
            grants_server.DISCARDS_PER_PAGE_200
        )
        assert tuple(len(p.records) for p in pages) == (
            grants_server.SURVIVORS_PER_PAGE_200
        )
        assert summary == {
            "pages": 3,
            # With nothing stored to resume, the walk starts at 0 and says so.
            "from_page": 0,
            "received": grants_server.TOTAL,
            "records": grants_server.ORGANISATIONS,
            "discarded": grants_server.NATURAL_PERSONS,
            "total_elements": grants_server.TOTAL,
        }

    def test_a_page_size_not_dividing_the_total_leaves_a_short_page(self):
        """600 = 250 + 250 + 100: the short last page."""
        with client_with(grants_server.server()) as c:
            pages, summary = _walk(c, page_size=250)

        assert [p.received for p in pages] == [250, 250, 100]
        assert summary["received"] == grants_server.TOTAL
        assert summary["records"] == grants_server.ORGANISATIONS
        assert summary["discarded"] == grants_server.NATURAL_PERSONS

    def test_requests_the_day_in_dd_mm_yyyy_and_requires_the_caveat(self):
        """A date with day and month swapped answers another day without error, so `walk_day` formats a `date` in one place."""
        seen = {}

        # One record is enough to complete the walk, and an empty window is refused.
        one = grants_server.day_records()[:1]

        def handler(request):
            seen["params"] = dict(request.url.params)
            return httpx.Response(
                200,
                content=json.dumps(
                    grants_server.envelope(one, page=0, page_size=200)
                ).encode("utf-8"),
            )

        with client_with(handler) as c:
            _walk(c, page_size=200)

        assert seen["params"]["fechaDesde"] == grants_server.BDNS_DAY
        assert seen["params"]["fechaHasta"] == grants_server.BDNS_DAY
        assert seen["params"]["pageSize"] == "200"
        assert seen["params"]["page"] == "0"

    @pytest.mark.parametrize("key", ["advertencia", "content"])
    def test_an_envelope_without_a_required_key_is_refused(self, key):
        # An `IngestError`, not a `KeyError` the orchestrator cannot catch.
        def handler(request):
            body = grants_server.envelope([], page=0, page_size=200)
            del body[key]
            return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

        with client_with(handler) as c:
            with pytest.raises(InvalidResponse):
                _walk(c, page_size=200)

    def test_each_pages_url_reproduces_its_request(self):
        """A URL without `page` would repeat as another page."""
        with client_with(grants_server.server()) as c:
            pages, _summary = _walk(c, page_size=250)

        for p in pages:
            assert p.url.startswith(grants_url())
            assert f"page={p.number}" in p.url
            assert "pageSize=250" in p.url
            assert "03%2F09%2F2026" in p.url

    def test_an_empty_page_before_completion_raises_instead_of_looping(self):
        """It must neither close the day short nor keep asking."""

        def alter(number, body):
            if number == 1:
                body["content"] = []
            return body

        with client_with(grants_server.server(alter=alter)) as c:
            with pytest.raises(IncompletePagination):
                _walk(c, page_size=200)

    def test_a_total_elements_that_changes_midway_raises(self):
        """The day grew from 527 to 600 records in 24 hours once, so this happens."""

        def alter(number, body):
            if number == 2:
                body["totalElements"] = 700
            return body

        with client_with(grants_server.server(alter=alter)) as c:
            with pytest.raises(IncompletePagination):
                _walk(c, page_size=200)

    def test_the_empty_day_refusal_runs_before_the_stop(self):
        """With `total = 0` the stop condition holds at once, so the refusal has to run before it."""
        pages: list = []

        def handler(request):
            body = grants_server.envelope([], page=0, page_size=200)
            pages.append(body["number"])
            return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

        with client_with(handler) as c:
            with pytest.raises(EmptyWindow):
                _walk(c, page_size=200)

        # One request: a refused window is not paged further.
        assert pages == [0]

    def test_invalid_page_size_raises_value_error(self):
        with client_with(grants_server.server()) as c:
            with pytest.raises(ValueError):
                _walk(c, page_size=0)

    def test_more_records_than_declared_raises(self):
        """No page arrives empty here, so only the final comparison can catch it."""

        def alter(number, body):
            body["totalElements"] = 500
            return body

        with client_with(grants_server.server(alter=alter)) as c:
            with pytest.raises(IncompletePagination, match="600"):
                _walk(c, page_size=200)


class TestResumeTheWalk:
    """`walk_day` resumes from a `Resumption`, five bare values that the caller computes from L0."""

    @staticmethod
    def _control(records, *, page, page_size, received_before, total=None):
        """The `Resumption` L0 would give after storing pages 0..`page` of `records`."""
        content = grants_server.envelope(
            records, page=page, page_size=page_size
        )["content"]
        survivors, discarded = filter_natural_persons(content)
        return Resumption(
            control_page=page,
            received_before=received_before,
            total_elements=grants_server.TOTAL if total is None else total,
            content_hash=canonical_hash(serialize_canonical(survivors)),
            discarded=discarded,
        )

    def test_starts_at_the_control_page_and_not_at_page_zero(self):
        records = grants_server.day_records()
        requested: list = []
        with client_with(
            grants_server.server(records, requested=requested)
        ) as c:
            pages, summary = _walk(
                c,
                page_size=200,
                resumption=self._control(
                    records, page=1, page_size=200, received_before=200
                ),
            )

        assert requested == [(1, 200), (2, 200)]
        assert [p.number for p in pages] == [1, 2]
        assert summary["from_page"] == 1
        # These three count this pass only; the coverage of the day is `redacted_pages.coverage`.
        assert summary["pages"] == 2
        assert summary["received"] == 400
        assert summary["total_elements"] == grants_server.TOTAL

    def test_a_total_unlike_the_stored_one_abandons_the_resumption(self):
        """Raising would never converge, so the whole day is walked again."""
        records = grants_server.day_records()
        requested: list = []
        with client_with(
            grants_server.server(records, requested=requested)
        ) as c:
            pages, summary = _walk(
                c,
                page_size=200,
                resumption=self._control(
                    records,
                    page=1,
                    page_size=200,
                    received_before=200,
                    total=527,
                ),
            )

        assert requested == [(1, 200), (0, 200), (1, 200), (2, 200)]
        assert [p.number for p in pages] == [0, 1, 2]
        assert summary["from_page"] == 0
        assert summary["received"] == grants_server.TOTAL

    def test_different_content_on_the_control_page_abandons_it(self):
        """The total holds still and the records of the control page change."""
        records = grants_server.day_records()
        control = self._control(
            records, page=1, page_size=200, received_before=200
        )
        altered = control._replace(content_hash=canonical_hash("[]"))

        requested: list = []
        with client_with(
            grants_server.server(records, requested=requested)
        ) as c:
            _, summary = _walk(c, page_size=200, resumption=altered)

        assert requested == [(1, 200), (0, 200), (1, 200), (2, 200)]
        assert summary["from_page"] == 0

    def test_a_different_discard_on_the_control_page_abandons_it_too(
        self,
    ):
        """Natural persons never reach L0, so the content hash cannot see that new ones arrived."""
        records = grants_server.day_records()
        control = self._control(
            records, page=1, page_size=200, received_before=200
        )
        altered = control._replace(discarded=control.discarded + 1)

        requested: list = []
        with client_with(
            grants_server.server(records, requested=requested)
        ) as c:
            _, summary = _walk(c, page_size=200, resumption=altered)

        assert requested == [(1, 200), (0, 200), (1, 200), (2, 200)]
        assert summary["from_page"] == 0

    def test_the_final_check_of_the_walk_counts_the_prefix_too(self):
        """The resumption lies about what was already received (0 and not 200), so the day must not close."""
        records = grants_server.day_records()
        control = self._control(
            records, page=1, page_size=200, received_before=0
        )
        with client_with(grants_server.server(records)) as c:
            with pytest.raises(IncompletePagination):
                _walk(c, page_size=200, resumption=control)

    def test_a_server_ignoring_page_does_not_slip_in_via_resumption(self):
        """A resumed walk starts with few ids seen; the duplicate guard still has to bite."""
        records = grants_server.day_records()
        control = self._control(
            records, page=1, page_size=200, received_before=200
        )

        def handler(request):
            page_size = int(request.url.params.get("pageSize", 20))
            body = grants_server.envelope(records, page=0, page_size=page_size)
            return httpx.Response(200, content=json.dumps(body).encode("utf-8"))

        with client_with(handler) as c:
            with pytest.raises(IncompletePagination, match="same record") as excinfo:
                _walk(c, page_size=200, resumption=control)
        # The message is stored in `daily_counts.error_action` and the page is unfiltered: its first id may be a person's.
        assert str(records[0]["id"]) not in str(excinfo.value)


class TestAPageThatOverlapsThePreviousOnes:
    """A day that shifts one position mid pass keeps `totalElements` while one record arrives twice and one never."""

    DAY = grants_server.DAY

    def _record(self, id_: int) -> dict:
        return {
            "id": id_,
            "fechaConcesion": self.DAY.isoformat(),
            "beneficiario": f"A1111111{id_ % 10} ENTITY {id_}",
        }

    def _shifting_server(self, before: list[int], after: list[int]):
        """Page 0 serves the day as it was and every other page the day after one record added and one removed."""
        states = {
            0: [self._record(i) for i in before],
            1: [self._record(i) for i in after],
        }

        def handler(request):
            page = int(request.url.params["page"])
            page_size = int(request.url.params["pageSize"])
            records = states[min(page, 1)]
            return httpx.Response(
                200,
                content=json.dumps(
                    grants_server.envelope(records, page=page, page_size=page_size)
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )

        return handler

    def test_a_day_that_shifts_one_position_does_not_pass_as_complete(self):
        """2000 is added in front and 996 removed, so page 1 starts with 998, the last of page 0."""
        handler = self._shifting_server(
            before=[1000, 999, 998, 997, 996, 995],
            after=[2000, 1000, 999, 998, 997, 995],
        )
        delivered: list = []
        with client_with(handler) as c:
            with pytest.raises(IncompletePagination, match="same record") as excinfo:
                walk_day(c, day=self.DAY, page_size=3, on_receive=delivered.append)
        # The repeating page is not written.
        assert [p.number for p in delivered] == [0]
        # The page is unfiltered and the message is stored, so it names no id.
        assert "998" not in str(excinfo.value)

    def test_an_id_repeated_within_one_page_is_refused_too(self):
        """The same id twice within one page is the same fault."""
        page = [self._record(i) for i in (1000, 999, 999)]
        handler = grants_server.server(page)
        with client_with(handler) as c:
            with pytest.raises(IncompletePagination, match="same record"):
                walk_day(c, day=self.DAY, page_size=3, on_receive=lambda _: None)

    def test_a_record_without_integer_id_reaches_l0_and_keeps_the_day(self):
        """One bad record must not fail the whole day: L1 quarantines it alone (`parsing/grants.py`)."""
        records = [self._record(i) for i in (1000, 999, 998)]
        records[0]["id"] = None
        del records[1]["id"]
        handler = grants_server.server(records)
        delivered: list = []
        with client_with(handler) as c:
            summary = walk_day(
                c, day=self.DAY, page_size=3, on_receive=delivered.append
            )
        assert summary["received"] == 3
        assert [r.get("id", "missing") for r in delivered[0].records] == [None, "missing", 998]

    def test_a_record_without_id_arriving_twice_is_refused(self):
        """Without an `id` the key is the whole record."""
        without_id = self._record(999)
        del without_id["id"]
        records = [self._record(1000), without_id, dict(without_id), self._record(998)]
        handler = grants_server.server(records)
        delivered: list = []
        with client_with(handler) as c:
            with pytest.raises(IncompletePagination, match="same record"):
                walk_day(c, day=self.DAY, page_size=2, on_receive=delivered.append)
        assert [p.number for p in delivered] == [0]

    def test_two_different_records_without_id_are_not_a_repeat(self):
        a, b = self._record(999), self._record(997)
        del a["id"], b["id"]
        handler = grants_server.server([self._record(1000), a, b])
        with client_with(handler) as c:
            summary = walk_day(c, day=self.DAY, page_size=3, on_receive=lambda _: None)
        assert summary["received"] == 3

    def test_a_day_without_overlaps_still_passes_when_pages_touch(self):
        """The last id of a page and the first of the next are neighbours, not equals."""
        ids = [1000, 999, 998, 997, 996, 995]
        handler = grants_server.server([self._record(i) for i in ids])
        with client_with(handler) as c:
            summary = walk_day(
                c, day=self.DAY, page_size=3, on_receive=lambda _: None
            )
        assert summary["received"] == 6 and summary["pages"] == 2


class TestTheMaintenanceBody:
    """BDNS's `ERR_MANTENIMIENTO_BBDD` body (HTTP 200, valid JSON) is read neither as a count nor as a page.

    The client stops it for lacking `advertencia`, hence the message assertions (docs/sources/bdns.md)."""

    @staticmethod
    def _client_in_maintenance(requests: list):
        """A client with the default three retries and no wait, against a source that always answers that body."""

        def handler(request):
            requests.append(dict(request.url.params))
            return httpx.Response(
                200,
                content=MAINTENANCE_BODY,
                headers={"content-type": "application/json"},
            )

        return Client(transport=httpx.MockTransport(handler), base_wait=0)

    def test_the_day_probe_does_not_read_it_as_a_count(self):
        requests: list = []
        with self._client_in_maintenance(requests) as c:
            with pytest.raises(InvalidResponse, match="advertencia"):
                count_day(c, grants_server.DAY)

        # Retried like any invalid shape.
        assert len(requests) == 3
        assert all(p["pageSize"] == "1" for p in requests)

    def test_the_day_walk_does_not_read_it_as_a_page(self):
        requests: list = []
        pages: list = []
        with self._client_in_maintenance(requests) as c:
            with pytest.raises(InvalidResponse, match="advertencia"):
                walk_day(
                    c,
                    day=grants_server.DAY,
                    page_size=200,
                    on_receive=pages.append,
                )

        # No page reached the L0 writer.
        assert pages == []
        # Three attempts on page 0 and no more.
        assert [p["page"] for p in requests] == ["0", "0", "0"]


@pytest.mark.parametrize("value", [True, False, 2.0, "2", [2], {"a": 2}, None])
def test_a_non_integer_id_is_not_that_of_a_grant(value):
    """`True == 1` and `2.0 == 2`, but the projection quarantines those records."""
    assert grant_id_of({"id": value}) is None


def test_a_records_integer_id_is_that_of_its_grant():
    assert grant_id_of({"id": 2}) == 2
    assert grant_id_of({"id": 0}) == 0
    assert grant_id_of({}) is None
