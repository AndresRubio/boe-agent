"""Metrics, search and dossier draw the lines of their command, with every natural person masked and
with no link and no dossier. The command still prints the NIF whole."""

import re
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from boe_agent.chat import schema
from boe_agent.commands import search, coverage, dossier, metrics, delays
from boe_agent.db import dossier as db_dossier
from boe_agent.db.buyers import project_buyers
from boe_agent.domain.commitments import COMMITMENTS_LABEL
from boe_agent.domain.dossier_input import Text, classify
from boe_agent.web import app as web_app
from boe_agent.web.app import PERSON_MESSAGE, TEMPLATES, Settings, create_app
from boe_agent.web.links import mask_persons
from tests.commands.test_metrics import RecordingConnection
from tests.db.test_metrics import _grant
from tests.db.test_views import (
    _seed_grants, _seed_boe_observation, _seed_swept_window,
)
from tests.web.conftest import DNI, lines_of, split_up

pytestmark = pytest.mark.db

#: The NIF of the seeded person, as BDNS masks it.
MASKED_DNI = "****5678*"


def _client_without_db():
    """An app whose copy does not answer: what is served without connecting still is, and what needs
    the database is a 503."""
    dead = "postgresql://x:y@127.0.0.1:1/boe"
    return TestClient(create_app(Settings(pages_dsn=dead, chat_dsn=dead)))


def test_search_without_text_is_the_form(demo):
    response = demo["client"].get("/search")
    assert response.status_code == 200
    assert lines_of(response.text) == []
    assert '<form class="page-form" action="/search"' in response.text


def test_a_natural_person_comes_out_masked_and_unlinked(demo):
    html = demo["client"].get("/search", params={"q": "persona"}).text
    assert DNI not in html and MASKED_DNI in html
    assert f'href="/dossier/{DNI}"' not in html and 'href="/dossier/*' not in html


def test_dossier_by_nif(demo):
    resolution = db_dossier.resolve(demo["admin"], classify("A08435356"))
    found = db_dossier.read_dossier(demo["admin"], resolution.key, tables=dossier.REQUIRED_TABLES)
    expected, _ = dossier.output_lines("A08435356", resolution, found, on_web=True)
    assert lines_of(demo["client"].get("/dossier/A08435356").text) == split_up(expected)


@pytest.mark.parametrize("route, params", (
    ("/dossier", {"q": DNI}),
    ("/dossier", {"q": "persona fisica de prueba"}),  # resolves by text to nif:12345678Z
))
def test_no_dossier_of_a_natural_person(demo, route, params):
    assert lines_of(demo["client"].get(route, params=params).text) == [PERSON_MESSAGE]


@pytest.mark.parametrize("route, params", (
    ("/dossier/lanzarote", None),
    ("/dossier", {"q": "lanzarote"}),
))
def test_person_shaped_word_without_digits_is_searched_as_text(demo, route, params):
    """`classify("LANZAROTE")` is a `Nif`: without a digit it is neither a person nor a NIF, so it is
    searched as a name."""
    resolution = db_dossier.resolve(demo["admin"], Text("lanzarote"))
    expected, _ = dossier.output_lines("lanzarote", resolution, None, on_web=True)
    lines = lines_of(demo["client"].get(route, params=params).text)
    assert PERSON_MESSAGE not in lines
    assert lines == expected


def test_an_empty_nif_is_the_form(demo):
    assert demo["client"].get("/dossier/%20").status_code == 200


def test_masked_text_is_not_searched(demo):
    html = demo["client"].get("/dossier", params={"q": "****1234*"}).text
    assert lines_of(html) == [dossier.MASKED_MESSAGE]


@pytest.mark.parametrize("route", ("/search", "/dossier"))
def test_a_nul_in_the_input_is_a_400_and_not_a_500(demo, route):
    r = demo["client"].get(route, params={"q": "cruz\x00roja"})
    assert r.status_code == 400
    assert "the input is not valid" in r.text


#: A search that carries the lines of a report: a group heading and a measure.
INVENTED_MEASURE = (
    "x\nawardees [contracts]:\n"
    "awarded without a tender: 99/100 = 99.000%  [official data]\nend"
)


@pytest.mark.parametrize("route, params", (
    ("/search", {"q": INVENTED_MEASURE}),
    ("/dossier", {"q": INVENTED_MEASURE}),
    # Without the slash: a `%2F` in the path does not reach `/dossier/{nif}`.
    (f"/dossier/{quote(INVENTED_MEASURE.replace('99/100 = ', ''), safe='')}", None),
))
def test_a_typed_newline_does_not_render_an_invented_figure(demo, route, params):
    """A link with line breaks in the search would draw a measure that is not from the database, with
    its bar, inside a card of the page."""
    html = demo["client"].get(route, params=params).text
    assert "awarded without a tender" in html, "the search is not repeated: the test looks at nothing"
    assert 'class="ln measure' not in html
    assert not any(line.startswith("awarded without a tender") for line in lines_of(html))


def test_a_masked_key_counts_as_a_person():
    assert web_app._is_of_person("nif:****5678*")
    assert not web_app._is_of_person("nif:Q2866001G")


def test_a_buyer_nif_is_text_and_a_company_nif_is_a_link(demo):
    """`Q2826000H` is the buyer of the seeded contract and `A08435356` its awardee, on one page."""
    html = demo["client"].get("/search", params={"q": "prueba"}).text
    assert "Q2826000H" in html
    assert 'href="/dossier/Q2826000H"' not in html
    assert 'href="/dossier/A08435356"' in html


def test_buyers_are_read_once_with_the_first_page_rendering_lines(demo, monkeypatch):
    reads = []
    real_read = web_app.read

    def counted(conn, **kwargs):
        reads.append(kwargs["tables"])
        return real_read(conn, **kwargs)

    monkeypatch.setattr(web_app, "read", counted)
    client = demo["client"]
    client.get("/search")  # the form without lines does not need them
    assert [t for t in reads if t == ("buyers",)] == []
    client.get("/search", params={"q": "prueba"})
    client.get("/search", params={"q": "cruz"})
    assert [t for t in reads if t == ("buyers",)] == [("buyers",)]


def _seed_beneficiary_without_nif(conn, person_id: int, name: str) -> str:
    """An `idp:N` entity: a beneficiary whose NIF BDNS did not publish."""
    conn.execute(
        "INSERT INTO entities (person_id, preferred_name, preferred_name_source,"
        "                     entity_kind)"
        " VALUES (%s, %s, 'bdns', 'unclassified')",
        (person_id, name),
    )
    key = f"idp:{person_id}"
    conn.execute(
        "INSERT INTO entity_names (entity_key, name_raw, source, occurrences)"
        " VALUES (%s, %s, 'bdns', 1)",
        (key, name),
    )
    conn.commit()
    return key


@pytest.mark.parametrize("route, params", (
    ("/dossier", {"q": "zzzquiroga"}),
    ("/dossier/zzzquiroga", None),
))
def test_an_idp_entity_has_no_dossier(demo, route, params):
    """A text that resolves to one `idp:N` entity gets the message of natural persons and no line of
    a dossier."""
    key = _seed_beneficiary_without_nif(demo["admin"], 7_777_001, "ZZZQUIROGA WITHOUT NIF")
    resolution = db_dossier.resolve(demo["admin"], classify("zzzquiroga"))
    assert isinstance(resolution, db_dossier.UniqueKey) and resolution.key == key
    response = demo["client"].get(route, params=params)
    assert response.status_code == 200
    assert lines_of(response.text) == [PERSON_MESSAGE]


def test_an_empty_buyer_is_not_stored(demo):
    """If `buyers` is empty when the first page is drawn, the next one reads it again: buyers are not
    linked for as long as the app lives."""
    admin = demo["admin"]
    admin.execute("DELETE FROM buyer_spellings")
    admin.execute("DELETE FROM buyers")
    admin.commit()
    client = demo["client"]
    # The page is drawn without its buyers block and reads an empty set; if it kept it, the buyer
    # would be linked afterwards.
    assert "Q2826000H" not in client.get("/search", params={"q": "prueba"}).text
    project_buyers(admin)
    admin.commit()
    html = client.get("/search", params={"q": "prueba"}).text
    assert "Q2826000H" in html
    assert 'href="/dossier/Q2826000H"' not in html


@pytest.mark.parametrize("template", (
    "{{ 'Q2826000H' | link }}",
    "{{ 'Q2826000H' | link(missing) }}",
))
def test_a_filter_without_the_set_of_buyers_fails(template):
    with pytest.raises(TypeError):
        TEMPLATES.env.from_string(template).render()


# --- every page draws exactly the lines of its command -----------------------------------


def _home_lines(admin):
    rows = coverage.read_coverage(admin)
    return coverage.lines([f for f in rows if f[1] in db_dossier.PERIOD_FIGURES])


def _metrics_lines(admin, period=None):
    """The lines of `commands.metrics` for `period` (`None`: everything loaded)."""
    found = metrics.read_metrics(admin, period)
    return metrics.report_lines(found.rows, found.companions, metrics.measures(),
                                in_period=found.in_period,
                                page_companions=found.page_companions, period=period)


def _coverage_lines(admin, months):
    """The lines of `commands.coverage` for the period of `months`."""
    period = metrics.read_period(months)
    return coverage.coverage_lines(coverage.read_coverage(admin, period), period)


def _dossier_lines(admin, text, shape=None):
    """The lines of `commands.dossier` for `text`. `shape` requires that kind of resolution first: a
    seed that stopped giving candidates for "cruz" would still match the page and test another
    branch."""
    resolution = db_dossier.resolve(admin, classify(text))
    if shape is not None:
        assert isinstance(resolution, shape), (text, resolution)
    found = None
    if isinstance(resolution, db_dossier.UniqueKey):
        found = db_dossier.read_dossier(admin, resolution.key, tables=dossier.REQUIRED_TABLES)
    return dossier.output_lines(text, resolution, found, on_web=True)[0]


#: Each page and what its command prints, read with the admin role.
PAGES = {
    "/": _home_lines,
    "/coverage": lambda admin: coverage.lines(coverage.read_coverage(admin)),
    "/coverage?since=&until=": lambda admin: coverage.lines(coverage.read_coverage(admin)),
    "/coverage?since=2025-01": lambda admin: _coverage_lines(admin, ["2025-01"]),
    "/coverage?since=2024-12&until=2025-02": lambda admin: _coverage_lines(
        admin, ["2024-12", "2025-02"]),
    "/delays": lambda admin: delays.delay_lines(delays.read_delays(admin)),
    "/metrics": lambda admin: _metrics_lines(admin),
    "/metrics?since=&until=": lambda admin: _metrics_lines(admin),
    "/metrics?since=2025-01": lambda admin: _metrics_lines(
        admin, metrics.read_period(["2025-01"])),
    "/metrics?since=2025-02": lambda admin: _metrics_lines(
        admin, metrics.read_period(["2025-02"])),
    "/metrics?since=2024-12&until=2025-01": lambda admin: _metrics_lines(
        admin, metrics.read_period(["2024-12", "2025-01"])),
    "/search?q=prueba": lambda admin: search.search_lines(
        "prueba", search.read_search(admin, "prueba")),
    "/search?q=cruz": lambda admin: search.search_lines(
        "cruz", search.read_search(admin, "cruz")),
    "/search": lambda admin: [],
    "/dossier?q=A08435356": lambda admin: _dossier_lines(admin, "A08435356"),
    "/dossier?q=Q2866001G": lambda admin: _dossier_lines(admin, "Q2866001G"),
    "/dossier?q=cruz": lambda admin: _dossier_lines(admin, "cruz", db_dossier.Candidates),
    "/dossier?q=nobody at all": lambda admin: _dossier_lines(admin, "nobody at all"),
    "/dossier": lambda admin: [],
    f"/dossier/{DNI}": lambda admin: [PERSON_MESSAGE],
}

#: The routes of `PAGES` that answer 404: nothing matches, so the address names no resource.
#: Candidates, an empty dossier and both refusals are pages with content.
NOT_FOUND_ROUTES = frozenset({"/dossier?q=nobody at all"})


@pytest.mark.parametrize("route", PAGES)
def test_every_command_line_is_an_element_with_its_exact_text(demo, route):
    """No line more, none less and no character changed: the text of each `.ln`, in order, is the
    command's line (hidden separators included), after the chat's mask.

    The replacement by hand is there because a mask that covered more than the person's NIF would
    change the page and the expectation together. The seed has a single natural person."""
    response = demo["client"].get(route)
    assert response.status_code == (404 if route in NOT_FOUND_ROUTES else 200)
    raw = split_up(PAGES[route](demo["admin"]))
    expected = [mask_persons(line) for line in raw]
    assert expected == [line.replace(DNI, MASKED_DNI) for line in raw]
    assert lines_of(response.text) == expected
    assert response.text.count('class="ln') == len(expected)


@pytest.mark.parametrize("route", ("/metrics", "/coverage"))
def test_without_period_reads_stored_and_with_period_live(demo, route):
    """A grant seeded without recomputing: the live reading changes and the stored one does not."""
    admin = demo["admin"]

    def drawn(params=None):
        return lines_of(demo["client"].get(route, params=params).text)

    period = {"since": "2025-01", "until": "2025-12"}
    before, before_the_period = drawn(), drawn(period)
    _seed_grants(admin, [_grant(3)])
    admin.commit()
    live = [mask_persons(line) for line in split_up(PAGES[route](admin))]
    assert live != before
    assert drawn() == before
    assert drawn(period) != before_the_period


def test_home_renders_both_ledgers_days_in_coverage_order(demo):
    """The `demo` seed has one BDNS window and no BOE one; here are two of each ledger, seeded in the
    reverse of the order they are drawn."""
    admin = demo["admin"]
    _seed_swept_window(admin, "2024-12-10", "2024-12-20 06:00:00+00")
    _seed_boe_observation(admin, "2025-01-03", declared=4, stored=3)
    _seed_boe_observation(admin, "2025-01-02", declared=2, stored=2)
    admin.commit()
    lines = lines_of(demo["client"].get("/").text)
    assert lines == _home_lines(admin)
    assert [line.split(":")[0] for line in lines] == [
        "grants/windows of the month swept/2024-12",
        "grants/windows of the month swept/2025-01",
        "contracts/summary completeness/2025-01-02",
        "contracts/summary completeness/2025-01-03",
    ]


def test_home_does_not_read_coverage_figures_it_does_not_render(demo, monkeypatch):
    """Several of the other figures scan a whole ledger: with them `/` went past the 30 s of the page
    role."""
    real_connections, recorders = [], []
    real_connect = web_app.connect_db

    def record(dsn):
        real_connections.append(real_connect(dsn))
        recorders.append(RecordingConnection(real_connections[-1]))
        return recorders[-1]

    monkeypatch.setattr(web_app, "connect_db", record)
    try:
        assert demo["client"].get("/").status_code == 200
    finally:
        for conn in real_connections:
            conn.close()
    statements = [s for conn in recorders for transaction in conn.transactions
                  for s in transaction]
    assert [s for s in statements if "v_coverage" in s] == [db_dossier.PERIOD_QUERY]


@pytest.mark.parametrize("route", ("/metrics", "/search?q=prueba"))
def test_the_command_still_prints_the_persons_nif(demo, route):
    """The mask is applied when drawing, not in the command. That these two pages carry the NIF is
    what makes the test above look at the mask."""
    assert any(DNI in line for line in PAGES[route](demo["admin"]))


#: Every page of the demo, with the inputs through which a typed NIF comes back to the screen (the
#: box, the summary of `search`, the reason of a bad period). `/` and `/delays` list no NIF and take no
#: text.
PAGES_WITHOUT_PERSONS = (
    "/", "/delays", "/metrics", f"/metrics?since={DNI}", "/coverage",
    f"/coverage?since={DNI}", "/search?q=persona", "/search?q=prueba", f"/search?q={DNI}",
    "/search?q=12.345.678-Z", f"/dossier?q={DNI}", f"/dossier?q={DNI.lower()}", f"/dossier/{DNI}",
    "/dossier?q=persona fisica de prueba", f"/ask?q=¿qué cobró {DNI}?",
)


@pytest.mark.parametrize("route", PAGES_WITHOUT_PERSONS)
def test_a_persons_nif_reaches_no_pages_html(demo, route):
    """Not in the lines, the box or an error message: no written form of the NIF is readable."""
    html = demo["client"].get(route).text
    assert "12345678" not in html.replace(".", "").replace("-", "").replace(" ", "")


@pytest.mark.parametrize("route", ("/metrics", "/search?q=prueba", "/dossier?q=A08435356"))
def test_an_organisation_nif_is_still_printed_and_linked(demo, route):
    """The mask only touches persons: a company's NIF comes out whole and linked to its dossier."""
    html = demo["client"].get(route).text
    assert re.search(r'<a href="/dossier/A08435356">(?:nif:)?A08435356</a>', html)


@pytest.mark.parametrize("route", [*PAGES, "/ask"])
def test_every_page_has_the_commitments_label_once(demo, route):
    """`base.html` puts it on every page, outside the command's lines, and the line builders do not
    carry it, so it does not show twice on the pages that draw a command about money."""
    html = demo["client"].get(route).text
    assert html.count(COMMITMENTS_LABEL) == 1
    assert COMMITMENTS_LABEL not in lines_of(html)


def test_an_error_page_has_the_label_too():
    response = _client_without_db().get("/metrics")
    assert response.status_code == 503
    assert response.text.count(COMMITMENTS_LABEL) == 1


def test_a_dossier_with_a_key_has_lines_of_every_shape(demo):
    """So the invariant above looks at something: the dossier of a key draws title, sections,
    measures and groups."""
    html = demo["client"].get("/dossier", params={"q": "A08435356"}).text
    for css_class in ("ln title", "ln section", "ln measure", "ln group"):
        assert f'class="{css_class}' in html, css_class


def test_an_error_page_is_its_line_in_a_warning():
    response = _client_without_db().get("/coverage")
    assert response.status_code == 503
    assert lines_of(response.text) == ["OperationalError"]
    assert 'class="error-box' in response.text
    assert ' aria-current="page"' not in response.text   # no active entry


@pytest.mark.parametrize("route, active", (
    ("/", "/"), ("/coverage", "/coverage"), ("/delays", "/delays"),
    ("/metrics", "/metrics"), ("/dossier?q=cruz", "/dossier"), ("/ask", "/ask"),
    ("/search?q=cruz", None),
))
def test_navigation_highlights_the_page_and_the_box_goes_to_search(demo, route, active):
    html = demo["client"].get(route).text
    highlighted = re.findall(r'<a href="([^"]+)" aria-current="page">', html)
    assert highlighted == ([active] if active else [])
    assert '<form class="search-box" role="search" action="/search" method="get">' in html
    assert 'id="search-box-q" name="q"' in html


# --- the period of metrics and coverage --------------------------------------------------


@pytest.mark.parametrize("route, params, reason", (
    ("/metrics", {"since": "2025-13"}, "'2025-13' is not a YYYY-MM month (01 to 12)"),
    ("/metrics", {"since": "2025-1"}, "'2025-1' is not a YYYY-MM month (01 to 12)"),
    ("/metrics", {"since": "2025-01", "until": "x"}, "'x' is not a YYYY-MM month (01 to 12)"),
    ("/metrics", {"since": "2025-03", "until": "2025-01"}, "2025-03 is after 2025-01"),
    ("/metrics", {"until": "2025-02"}, "until without since: a period starts with since"),
    ("/coverage", {"since": "2025-13"}, "'2025-13' is not a YYYY-MM month (01 to 12)"),
    ("/coverage", {"since": "2025-03", "until": "2025-01"}, "2025-03 is after 2025-01"),
    ("/coverage", {"until": "2025-02"}, "until without since: a period starts with since"),
))
def test_a_bad_period_is_a_400_stating_the_shape_without_connecting(route, params, reason):
    response = _client_without_db().get(route, params=params)
    assert response.status_code == 400
    assert lines_of(response.text) == [
        reason,
        f"the period is given in YYYY-MM months: {route}?since=YYYY-MM (that month) or"
        f" {route}?since=YYYY-MM&until=YYYY-MM (from one to the other, both included)",
    ]
    assert 'class="error-box' in response.text
    assert "Traceback" not in response.text


def test_a_months_coverage_states_its_period_and_has_the_flag(demo):
    lines = lines_of(demo["client"].get("/coverage", params={"since": "2025-01"}).text)
    assert lines[0] == "## period: 2025-01 (1 month requested)"
    assert any(line.endswith(", in the period]") for line in lines)


def test_the_header_states_no_hand_written_period():
    """`base.html` has no data to take a period from: the home page says what is loaded."""
    html = _client_without_db().get("/coverage").text
    assert "<small>Grants (BDNS) and contracts (BOE)</small>" in html
    assert "Jan–Feb" not in html and "2025" not in html


def test_metrics_renders_the_buyer_and_awardee_blocks_with_the_page_role(demo):
    """The page role reads three views the chat does not, drawn after `v_metric_buyer_concentration`.
    The seed: two contracts of 1,000.00 from buyer Q2826000H, one of A08435356 and one of 12345678Z,
    with no notice in L0, both with a key."""
    response = demo["client"].get("/metrics")
    assert response.status_code == 200
    lines = lines_of(response.text)
    headers = [line for line in lines if line.startswith("## v_metric_")]
    buyer = headers.index("## v_metric_buyer_concentration [contracts] (1 rows)")
    assert headers[buyer + 1:buyer + 4] == [
        "## v_metric_buyer_concentration_top3 [contracts] (1 rows)",
        "## v_metric_awardee_dependency [contracts] (2 rows)",
        "## v_metric_buyer_awardee_pairs [contracts] (2 rows)",
    ]
    assert "   Q2826000H · 2 · 2000.00 · top3 = 2000.00/2000.00 = 100.000%" in lines
    assert ("   A08435356 · 1 · 1 · 1000.00 · main = 1000.00/1000.00 = 100.000%"
            " · Q2826000H · 0") in lines
    # Without a notice in L0 the months of the pair are null: `-`, never 0.
    assert "   Q2826000H · A08435356 · 1 · 1 · - · 1000.00 · 0" in lines


def test_metrics_renders_cpv_and_sme_with_the_page_role(demo):
    """The page role reads both metrics and their companion view, which the chat does not. The seed's
    two contracts have no CPV and no SME mark: one row without a code holding both lots, a buyer with
    no marked lot, and both companion figures at 2/2, the mark's one neutral."""
    response = demo["client"].get("/metrics")
    assert response.status_code == 200
    lines = lines_of(response.text)
    assert "## v_metric_cpv [contracts] (1 rows)" in lines
    assert "   - · - · 2 · 2 · 2000.00" in lines
    assert "## v_metric_sme [contracts] (1 rows)" in lines
    assert ("   Q2826000H · 2 · sme = 0/2 = 0.000% · 2 · sme_lots = 0/2 = 0.000% · 2000.00"
            " · sme_euros = 0/2000.00 = 0.000% · mixed = 0/2000.00 = 0.000%") in lines
    assert "   lot without a readable CPV: 2/2 = 100.000%  [current lots]" in lines
    assert "   awardee without an SME mark: 2/2 = 100.000%  [current contracts]" in lines
    measures = re.findall(r'<div class="ln measure([^"]*)"[^>]*>(.*?)</div>', response.text, re.S)
    (sme,) = [css_class for css_class, text in measures if "without an SME mark" in text]
    (cpv,) = [css_class for css_class, text in measures if "without a readable CPV" in text]
    # The mark is slate grey and the unreadable CPV at 100 % red.
    assert (sme.strip(), cpv.strip()) == ("tone-neutral", "tone-bad")


def test_the_dossier_renders_the_cpv_and_the_flag(demo):
    """`/dossier` reads with the page role the CPV and SME mark of what the NIF won and both companion
    figures of `v_coverage_pages`. A08435356 won one contract, without CPV or mark: one row without a
    code, 0/1 marked (no list, as nothing is mixed) and the companion figures at 2/2."""
    response = demo["client"].get("/dossier", params={"q": "A08435356"})
    assert response.status_code == 200
    lines = lines_of(response.text)
    assert "   what was bought, by the notice's CPV code (1 rows)" in lines
    tables = [t for t in re.findall(r'<table class="table">(.*?)</table>', response.text, re.S)
              if "cpv_code" in t.split("</thead>")[0]]
    assert len(tables) == 1
    assert lines_of(tables[0]) == ["   cpv_code · cpv_labels · notices · lots",
                                   "   - · - · 1 · 1"]
    measure = "   awards with an SME mark: 0/1 = 0.000%  [its current contracts]"
    assert measure in lines
    assert not any(line.startswith("   SME mark per award") for line in lines)
    assert "contracts/lot without a readable CPV: 2/2 = 100.000%  [current lots]" in lines
    assert ("contracts/awardee without an SME mark: 2/2 = 100.000%  [current contracts]"
            in lines)
    measures = re.findall(r'<div class="ln measure([^"]*)"[^>]*>(.*?)</div>', response.text, re.S)
    (marker,) = [css_class for css_class, text in measures if "with an SME mark" in text]
    assert marker.strip() == "tone-neutral"


@pytest.mark.parametrize("route", ("/delays", "/dossier/Q2866001G"))
def test_the_coverage_lines_of_a_page_come_from_the_stored_figures(demo, route):
    """The live coverage views take most of a minute on a real copy, so these pages read the stored
    ones: without the right to read the live views they answer the same lines."""
    before = lines_of(demo["client"].get(route).text)
    assert before
    for view in ("v_coverage", "v_coverage_pages"):
        demo["admin"].execute(f"REVOKE SELECT ON {view} FROM {schema.PAGES_ROLE}")
    demo["admin"].commit()
    response = demo["client"].get(route)
    assert response.status_code == 200
    assert lines_of(response.text) == before


def test_delays_renders_months_by_grantor_as_table_companions_measures(demo):
    """The test above fixes the text of each line and this one its shape: each month with grantors is
    a table whose rows are those read, and each companion figure of grants a measure with a bar."""
    reading = delays.read_delays(demo["admin"])
    by_month: dict[str, int] = {}
    for row in reading.by_grantor:
        by_month[row[0]] = by_month.get(row[0], 0) + 1
    assert by_month and max(by_month.values()) <= delays.MAX_ROWS  # no cut to count
    companions = [f for ledger, f, *_ in reading.companions if ledger == "grants"]
    assert companions

    html = demo["client"].get("/delays").text
    tables = [t for t in re.findall(r'<table class="table">(.*?)</table>', html, re.S)
              if "grantor_id" in t.split("</thead>")[0]]
    assert len(tables) == len(by_month)
    rows = [t.split("<tbody>")[1].count('<tr class="ln">') for t in tables]
    assert rows == [by_month[month] for month in sorted(by_month)]
    measures = re.findall(r'<div class="ln measure[^"]*"[^>]*>(.*?)</div>', html, re.S)
    for figure in companions:
        assert any(figure in m for m in measures), figure


def test_no_dossier_page_gives_a_terminal_command(demo):
    # The candidates and the line of matches without a NIF name the page, not a command.
    for params in ({"q": "cruz"}, {"q": "nobody at all"}):
        assert "python -m" not in demo["client"].get("/dossier", params=params).text, params


def test_a_dossier_that_does_not_match_is_a_404_with_its_lines(demo):
    response = demo["client"].get("/dossier", params={"q": "nobody at all"})
    assert response.status_code == 404
    assert "no entity or awardee matches" in response.text


#: A call title longer than `dossier.TEXT_WIDTH` with the DNI astride the cut.
TITLE_WITH_A_DNI_AT_THE_CUT = "A" * 91 + f" {DNI} AND MORE TEXT BEHIND"


def test_a_dni_straddling_a_title_cut_comes_out_masked(demo):
    """The cut falls inside the DNI (columns 92 to 100): cut before masking, what is left does not
    look like a NIF and its digits show."""
    admin = demo["admin"]
    admin.execute("UPDATE grants SET call_title = %s", (TITLE_WITH_A_DNI_AT_THE_CUT,))
    admin.commit()
    html = demo["client"].get("/dossier", params={"q": "Q2866001G"}).text
    assert "A" * 91 + " " + MASKED_DNI[:7] + "…" in html
    assert DNI[:7] not in html


def test_a_candidate_name_is_masked_before_it_is_cut():
    """The same in the list of candidates, which cuts the name on its own."""
    candidates = db_dossier.Candidates(
        rows=(("Q2866001G", TITLE_WITH_A_DNI_AT_THE_CUT, 1, 1, None, None),), total=1,
        without_dossier=0)
    lines, _ = dossier.output_lines("a", candidates, None, on_web=True, redact=mask_persons)
    assert not any(DNI[:7] in line for line in lines)
    assert any(MASKED_DNI[:7] + "…" in line for line in lines)
