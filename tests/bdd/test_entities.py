"""Steps for the entities derived from current grants: one per NIF, their kind,
the share without a NIF, the refusals and the command that recomputes them.

The grants are inserted directly (`tests.support.grants.seed`), because the
recomputation reads only that table. Each figure is recounted against it.
"""

import re
from decimal import Decimal
from pathlib import Path

from pytest_bdd import given, parsers, scenarios, then, when

from boe_agent.commands import entities as entities_command
from boe_agent.commands import recomputation
from boe_agent.db import dimension, entities
from boe_agent.db.connection import connect_db
from boe_agent.domain import entity_kind
from boe_agent.domain.errors import IngestError
from tests.support.connections import database_dsn, open_without_lock
from tests.support.grants import F_RED_CROSS, F_UTE, grants_of, seed, tombstone
from tests.support.network_scanner import imported_network_names

scenarios(
    "features/workflows/one-nif-is-one-entity.feature",
    "features/workflows/the-nif-says-what-an-entity-is.feature",
    "features/workflows/the-share-of-grants-without-a-nif-is-published.feature",
    "features/workflows/a-recomputation-never-empties-the-entities.feature",
    "features/workflows/recomputing-entities-uses-no-network.feature",
)

# The fixture and the number of grants of each NIF.
GRANTS_OF_NIF = {"Q2866001G": (F_RED_CROSS, 1925), "U02560001": (F_UTE, 180)}
# The only two NIFs of 2025-11-20 that publish the same name.
NIFS_WITH_THE_SAME_NAME = ("G14062277", "G37221959")
# A foreign entity's prefix: no rule and no entry in the curated list.
NIF_N = "N0085425G"


# --- what the database says ------------------------------------------------------


def _entity_rows(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT key, nif, person_id, preferred_name, "
            "       preferred_name_source, legal_form, is_ute "
            "FROM entities ORDER BY key"
        )
        return cur.fetchall()


def _spelling_rows(conn) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, entity_key, name_raw, source, occurrences "
            "FROM entity_names ORDER BY id"
        )
        return cur.fetchall()


def _snapshot(conn) -> tuple[list[tuple], list[tuple]]:
    """Both tables whole. A row count would miss every spelling set to zero."""
    return _entity_rows(conn), _spelling_rows(conn)


def _spellings_of(conn, key: str) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT name_raw, occurrences FROM entity_names WHERE entity_key = %s",
            (key,),
        )
        return dict(cur.fetchall())


def _count_by_name(conn, nif: str | None = None) -> dict[str, int]:
    """Current grants per published name, over the whole table or over the rows
    that the entity of `nif` claims: its NIF, or none and its person id."""
    condition = ""
    parameters: tuple[str, ...] = ()
    if nif is not None:
        condition = (
            " AND (beneficiary_nif = %s OR (beneficiary_nif IS NULL AND person_id = "
            "      (SELECT person_id FROM entities WHERE nif = %s)))"
        )
        parameters = (nif, nif)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT beneficiary_raw, count(*) FROM grants "
            f"WHERE valid_to IS NULL{condition} GROUP BY beneficiary_raw",
            parameters,
        )
        return dict(cur.fetchall())


def _entity_column(conn, column: str, nif: str):
    with conn.cursor() as cur:
        cur.execute(f"SELECT {column} FROM entities WHERE nif = %s", (nif,))
        ((value,),) = cur.fetchall()
    return value


# --- the grants ------------------------------------------------------------------


@given(parsers.parse("the current grants of NIF {nif}"))
def _grants_of_nif(context, conn, nif):
    fixture, count = GRANTS_OF_NIF[nif]
    grants = grants_of(fixture)
    assert len(grants) == count
    seed(conn, grants)
    context["nif"] = nif


@given("a current grant to a NIF that starts with N")
def _grant_with_prefix_n(conn):
    # Synthetic: the fixtures hold no NIF with that prefix.
    base = grants_of(F_RED_CROSS)[0]
    seed(
        conn,
        [
            base._replace(
                id=base.id + 900_000_001,
                grant_code=f"{base.grant_code}-N",
                beneficiary_nif=NIF_N,
                beneficiary_raw=f"{NIF_N} ENTIDAD EXTRANJERA DE PRUEBA (SINTETICA)",
                person_id=base.person_id + 900_000_001,
                aid_equivalent=Decimal("250.50"),
            )
        ],
    )


def _compute_then_close(context, conn, choose) -> None:
    """Computes the entities, closes the grants `choose` returns and keeps what
    the two tables hold after that."""
    grants = grants_of(F_RED_CROSS)
    seed(conn, grants)
    entities.project_entities(conn)
    to_close = choose(grants)
    assert tombstone(conn, [g.id for g in to_close]) == len(to_close)
    context.update(
        nif=grants[0].beneficiary_nif, closed=to_close, snapshot=_snapshot(conn)
    )


@given("the entities are computed and then every grant is closed")
def _all_closed(context, conn):
    _compute_then_close(context, conn, lambda grants: grants)


@given("the entities are computed and then all but three spellings lose their grants")
def _almost_all_closed(context, conn):
    def _almost_all(grants):
        kept = sorted({g.beneficiary_raw for g in grants})[:3]
        return [g for g in grants if g.beneficiary_raw not in kept]

    _compute_then_close(context, conn, _almost_all)


@given("the entities are computed and then one spelling loses its grants")
def _one_spelling_closed(context, conn):
    def _rarest_spelling(grants):
        by_name: dict[str, list] = {}
        for grant in grants:
            by_name.setdefault(grant.beneficiary_raw, []).append(grant)
        return min(by_name.items(), key=lambda pair: (len(pair[1]), pair[0]))[1]

    _compute_then_close(context, conn, _rarest_spelling)


@when("the entities are recomputed")
def _recomputed(context, conn):
    try:
        entities.project_entities(conn)
    except IngestError as exc:
        context["error"] = exc


# --- one entity per NIF ------------------------------------------------------------


@then(parsers.parse("there is one entity, keyed by NIF {nif}"))
def _one_entity(conn, nif):
    ((key, read_nif, person_id, *_),) = _entity_rows(conn)
    assert (key, read_nif) == (f"nif:{nif}", nif)
    # The source's person id groups the same spellings.
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT person_id FROM grants "
            "WHERE valid_to IS NULL AND beneficiary_nif = %s",
            (nif,),
        )
        assert cur.fetchall() == [(person_id,)]


@then("its spellings are exactly the distinct names on its current grants")
def _spellings_match(context, conn):
    nif = context["nif"]
    assert set(_spellings_of(conn, f"nif:{nif}")) == set(_count_by_name(conn, nif))


@then("it has more than one spelling")
def _several_spellings(context, conn):
    # Without this the relation above would hold for a single name.
    assert len(_spellings_of(conn, f"nif:{context['nif']}")) > 1


@then("each spelling counts the current grants that carry it")
def _occurrences_match(context, conn):
    nif = context["nif"]
    assert _spellings_of(conn, f"nif:{nif}") == _count_by_name(conn, nif)


@then("its preferred name is the spelling that most grants carry")
def _preferred_name(context, conn):
    # Worked out again here: most frequent, ties by code point order.
    by_name = _count_by_name(conn, context["nif"])
    expected = min(by_name.items(), key=lambda pair: (-pair[1], pair[0]))[0]
    assert _entity_column(conn, "preferred_name", context["nif"]) == expected


@then(parsers.parse("{first} and {second} are two entities"))
def _two_entities(context, conn, first, second):
    assert (first, second) == NIFS_WITH_THE_SAME_NAME
    with conn.cursor() as cur:
        cur.execute(
            "SELECT beneficiary_nif, beneficiary_raw FROM grants "
            "WHERE valid_to IS NULL AND beneficiary_nif = ANY(%s)",
            ([first, second],),
        )
        published = dict(cur.fetchall())
    # The source still has to publish one name under both NIFs.
    assert set(published) == {first, second}, published
    assert published[first].split(" ", 1)[-1] == published[second].split(" ", 1)[-1]
    with conn.cursor() as cur:
        cur.execute(
            "SELECT key, nif FROM entities WHERE nif = ANY(%s) ORDER BY nif",
            ([first, second],),
        )
        assert cur.fetchall() == [(f"nif:{first}", first), (f"nif:{second}", second)]
    context["published"] = published


@then("each of them keeps only its own spelling")
def _own_spelling(context, conn):
    for nif, raw in context["published"].items():
        others = {r for n, r in context["published"].items() if n != nif}
        spellings = _spellings_of(conn, f"nif:{nif}")
        assert raw in spellings, (nif, spellings)
        assert not (others & set(spellings)), (nif, spellings)


# --- what the NIF says --------------------------------------------------------------


@then(
    parsers.parse('the entity {nif} has joint venture "{flag}" and legal form {letter}')
)
def _joint_venture(conn, nif, flag, letter):
    assert _entity_column(conn, "is_ute", nif) is {"yes": True, "no": False}[flag]
    assert _entity_column(conn, "legal_form", nif) == letter


@then(parsers.parse("the entity {nif} is a nonprofit"))
def _is_nonprofit(conn, nif):
    assert _entity_column(conn, "entity_kind", nif) == "nonprofit"


@then(parsers.parse("only the curated list says so, with no rule for the prefix {prefix}"))
def _only_the_list(context, prefix):
    assert prefix not in entity_kind.load_prefixes()
    assert entity_kind.load_exceptions()[context["nif"]] == "nonprofit"


@then("that entity is unclassified")
def _is_unclassified(conn):
    assert _entity_column(conn, "entity_kind", NIF_N) == "unclassified"


@then(
    parsers.parse(
        "the coverage view counts {count:d} unclassified entity over the entities with a NIF"
    )
)
def _coverage_view(conn, count):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT numerator, denominator, population FROM v_coverage "
            "WHERE ledger = %s AND figure = %s",
            ("grants", "beneficiary without an entity kind"),
        )
        numerator, denominator, population = cur.fetchone()
        cur.execute("SELECT count(*) FROM entities WHERE nif IS NOT NULL")
        (with_nif,) = cur.fetchone()
    assert (numerator, denominator) == (count, with_nif)
    assert population == "entities with a NIF"


# --- the share without a NIF ---------------------------------------------------------


@then(parsers.parse("the share of grants without a NIF is {numerator:d} of {denominator:d}"))
def _share_of_grants(context, conn, numerator, denominator):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FILTER (WHERE beneficiary_nif IS NULL), count(*) "
            "FROM grants WHERE valid_to IS NULL"
        )
        assert cur.fetchone() == (numerator, denominator)
    share = entities.unattributed_share(conn)
    assert (share.numerator, share.denominator) == (numerator, denominator)
    assert round(share.percentage, 3) == 5.257
    context["share"] = share


@then("the share names its population")
def _share_population(context):
    population = context["share"].population
    assert "grants WHERE valid_to IS NULL" in population
    assert "not records received from the API" in population


@then("asking for it again writes nothing")
def _ask_again(context, conn):
    before = _snapshot(conn)
    assert entities.unattributed_share(conn) == context["share"]
    assert _snapshot(conn) == before


@then("each source person id without a NIF is its own entity")
def _one_entity_per_person(context, conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT person_id FROM grants "
            "WHERE valid_to IS NULL AND beneficiary_nif IS NULL"
        )
        people = {row[0] for row in cur.fetchall()}
        cur.execute("SELECT key, person_id FROM entities WHERE nif IS NULL")
        rows = cur.fetchall()
    assert len(people) > 1  # one synthetic entity for all of them would give 1
    assert {person for _, person in rows} == people
    assert {key for key, _ in rows} == {f"idp:{person}" for person in people}


@then("none of those entities has an invented NIF, legal form or joint venture flag")
def _nothing_invented(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM entities e WHERE e.nif IS NOT NULL AND NOT EXISTS ("
            "  SELECT 1 FROM grants g "
            "  WHERE g.valid_to IS NULL AND g.beneficiary_nif = e.nif)"
        )
        assert cur.fetchone() == (0,)
        cur.execute(
            "SELECT key, legal_form, is_ute FROM entities "
            "WHERE nif IS NULL AND (legal_form IS NOT NULL OR is_ute IS NOT NULL)"
        )
        assert cur.fetchall() == []


@then("the money without a NIF is a share of the aid equivalent")
def _share_of_money(context, conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT coalesce(sum(aid_equivalent) FILTER "
            "         (WHERE beneficiary_nif IS NULL), 0), "
            "       coalesce(sum(aid_equivalent), 0) "
            "FROM grants WHERE valid_to IS NULL"
        )
        expected = cur.fetchone()
    share = entities.share_of_unattributed_money(conn)
    assert (share.numerator, share.denominator) == expected
    assert isinstance(share.numerator, Decimal) and isinstance(share.denominator, Decimal)
    context["money_share"] = share


@then(
    parsers.parse("it is {money:f}% of the money against {records:f}% of the grants")
)
def _money_differs(context, conn, money, records):
    money_percentage = context["money_share"].percentage
    records_percentage = entities.unattributed_share(conn).percentage
    # `percentage` is None without a denominator.
    assert money_percentage is not None and records_percentage is not None
    assert round(money_percentage, 3) == money
    assert round(records_percentage, 3) == records
    assert money != records


@then("its population names the aid equivalent and warns against the face amount")
def _money_population(context):
    population = context["money_share"].population
    assert "aid_equivalent and not face_amount" in population
    assert "overstates" in population


# --- never emptied -----------------------------------------------------------------


def _held(context) -> tuple[int, int]:
    """Grants and distinct spellings the entities held before the recomputation."""
    _, spellings = context["snapshot"]
    return sum(occurrences for *_, occurrences in spellings), len(spellings)


@then("it is refused as empty, naming how many grants and spellings were held")
def _refused_as_empty(context):
    error = context.get("error")
    assert isinstance(error, dimension.EmptyDimension)
    grants, spellings = _held(context)
    assert grants > spellings  # or naming one figure would name both
    assert str(grants) in str(error) and str(spellings) in str(error)


@then("it is refused as shrunk, naming the grants held, the grants left and the limit")
def _refused_as_shrunk(context, conn):
    error = context.get("error")
    assert isinstance(error, dimension.ShrunkDimension)
    held, spellings = _held(context)
    # A guard that counted spellings would name those, which are far fewer.
    assert held > spellings
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM grants WHERE valid_to IS NULL")
        (left,) = cur.fetchone()
    message = str(error)
    assert str(held) in message, (held, message)
    assert str(left) in message, (left, message)
    assert f"{entities.SHRINKAGE_THRESHOLD:.0%}" in message, message


@then("the entities and their spellings are unchanged")
def _unchanged(context, conn):
    assert _snapshot(conn) == context["snapshot"]


@then("nothing is refused")
def _not_refused(context):
    assert "error" not in context, context.get("error")


@then("the lost spelling is still there, counting zero")
def _lost_spelling_kept(context, conn):
    lost = context["closed"][0].beneficiary_raw
    with conn.cursor() as cur:
        cur.execute("SELECT occurrences FROM entity_names WHERE name_raw = %s", (lost,))
        assert cur.fetchall() == [(0,)]
    assert lost not in _count_by_name(conn)


@then("every other spelling counts the current grants that still carry it")
def _others_match(context, conn):
    nif = context["nif"]
    stored = _spellings_of(conn, f"nif:{nif}")
    assert {name: n for name, n in stored.items() if n > 0} == _count_by_name(conn, nif)


# --- the command and the network ------------------------------------------------------


@given("the source code of the entities command")
def _command_source(context):
    context["code"] = Path(entities_command.__file__).read_text(encoding="utf-8")


@when("it is scanned for a network import")
def _scanned(context):
    context["network_imports"] = imported_network_names(context["code"])


@then("no network import is found")
def _no_network_import(context):
    assert context["network_imports"] == []


@when("the entities command is run")
def _runs_command(context, conn, monkeypatch, capsys):
    conn.commit()  # the command's migration step ends with a rollback
    monkeypatch.setattr(recomputation, "open_for_writing", open_without_lock(conn))
    entities_command._main()
    context["output"] = capsys.readouterr().out


@then("the database holds the entity and its spellings, committed")
def _committed(conn, container_dsn):
    # A second connection sees only what was committed.
    with connect_db(database_dsn(container_dsn, conn.info.dbname)) as second:
        ((key, *_),) = _entity_rows(second)
        spellings = _spellings_of(second, key)
        assert spellings == _count_by_name(second, key.removeprefix("nif:"))
        assert len(spellings) > 1


# A share: `label: n/d = p%  [population]`, or no percentage without a denominator.
_SHARE_LINE = re.compile(
    r"^ {2}(?P<label>[^:]+): "
    r"(?P<numerator>-?[\d.]+)/(?P<denominator>-?[\d.]+) = "
    r"(?P<percentage>no denominator|-?[\d.]+%)"
    r" {2}\[(?P<population>.+)\]$"
)
# The breakdown: its denominator, then `name: n thing, n thing` groups.
_BREAKDOWN_HEADER = re.compile(r"\d+ current grants")
_BREAKDOWN_ITEM = re.compile(r"\d+ [^\d,;]+")


def _is_breakdown_line(line: str) -> bool:
    header, *groups = line.split("; ")
    if not _BREAKDOWN_HEADER.fullmatch(header):
        return False
    for group in groups:
        _, colon, items = group.partition(": ")
        if not colon or not all(_BREAKDOWN_ITEM.fullmatch(i) for i in items.split(", ")):
            return False
    return True


@then("every printed line is a breakdown or a share with its denominator and population")
def _no_figure_alone(context):
    lines = context["output"].splitlines()
    shares = [line for line in lines if line.startswith("  ")]
    assert shares, context["output"]
    for line in shares:
        match = _SHARE_LINE.match(line)
        assert match and match["population"].strip(), line
    # No third shape: a bare `print` of a count would be neither.
    for line in lines:
        assert _SHARE_LINE.match(line) or _is_breakdown_line(line), line
    assert [line for line in lines if _is_breakdown_line(line)] == lines[:1]


@then("the shares without a NIF are printed, and a share with no denominator says so")
def _shares_printed(context):
    matches = [m for line in context["output"].splitlines() if (m := _SHARE_LINE.match(line))]
    assert {"unattributed grants", "unattributed money"} <= {m["label"] for m in matches}
    empty = [m for m in matches if Decimal(m["denominator"]) == 0]
    assert empty, context["output"]  # or the check below would watch nothing
    for match in empty:
        assert match["percentage"] == "no denominator", match[0]
