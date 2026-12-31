"""The chat role reads the NIF of a natural person already masked by the database.

A migrated database with two natural persons seeded and `demo_roles.sql` applied. It checks that
the database function matches the page's, that what the chat sees comes out masked, also when
transformed, that the other roles still read the real value, and what an attacker holding only
`boe_demo_chat` would try.
"""

import random
import re
from decimal import Decimal

import pytest
from psycopg import errors

from boe_agent.db.connection import connect_db
from boe_agent.db.grantors import project_grantors
from boe_agent.chat import schema
from boe_agent.web.links import mask_persons
from tests.support.demo_database import ROLES_SQL, apply_roles, query_as, role_dsn
from tests.support.stored_figures import recompute
from tests.db.test_metrics import _grant
from tests.db.test_views import _seed_grants, _seed_contracts, _seed_entity
from tests.web import test_links

pytestmark = pytest.mark.db

DNI = "12345678Z"
NIE = "X1234567L"
#: What must never reach the chat: the digits of both (the NIE is inside the DNI), forwards,
#: backwards, in hex, in ASCII codes and turned into letters by `translate`.
RAWS = ("12345678", "1234567", "87654321", "7654321", "31323334353637", "49505152535455",
        "BCDEFGH")
CIF = "Q2866001G"
#: Two persons masked as `****1119*`, in both orders: seeding order must not decide a test.
ONE_MASK = (("11111119Z", "99911119A"), ("99911119A", "11111119Z"))


@pytest.fixture
def base(migrated_connection, container_dsn):
    conn = migrated_connection
    _seed_entity(conn, DNI, f"PERSONA DE PRUEBA {DNI}", "unclassified")
    _seed_entity(conn, CIF, "CRUZ ROJA ESPAÑOLA", "unclassified")
    # Three grants of the person, the most common value of its column so that ANALYZE keeps it in
    # `pg_stats`, and one of a CIF.
    _seed_grants(conn, [
        _grant(1, beneficiary_nif=DNI, beneficiary_raw=f"{DNI} PERSONA DE PRUEBA"),
        _grant(2, beneficiary_nif=DNI, beneficiary_raw=f"{DNI} PERSONA DE PRUEBA"),
        _grant(3, beneficiary_nif=DNI, beneficiary_raw=f"{DNI} PERSONA DE PRUEBA"),
        _grant(4, beneficiary_nif=CIF, beneficiary_raw=f"{CIF} CRUZ ROJA ESPAÑOLA",
               aid_equivalent=Decimal("50.00")),
    ])
    project_grantors(conn)
    _seed_contracts(conn, [
        {"awardee_nif": NIE, "awardee_raw": "AUTONOMO DE PRUEBA"},
        {"document_id": "BOE-B-2025-9100", "awardee_nif": NIE,
         "awardee_raw": "AUTONOMO DE PRUEBA"},
        {"document_id": "BOE-B-2025-9200"},
    ])
    recompute(conn)
    apply_roles(conn)
    name = conn.info.dbname
    return {
        "admin": conn,
        "pages": role_dsn(container_dsn, name, schema.PAGES_ROLE),
        "chat": role_dsn(container_dsn, name, schema.CHAT_ROLE),
    }


def _seed_person(admin, number: int, nif: str, name: str) -> None:
    """A person with one grant and one contract of one euro."""
    _seed_entity(admin, nif, name, "unclassified")
    admin.execute("UPDATE entities SET person_id = %s WHERE nif = %s", (number, nif))
    _seed_grants(admin, [_grant(number, beneficiary_nif=nif)])
    _seed_contracts(admin, [{
        "document_id": f"BOE-B-2025-93{number}", "awardee_nif": nif, "awardee_raw": name,
        "buyer_nif": "Q2826000H", "award_amount": Decimal("1.00")}])


def _without_raws(something) -> None:
    """No seeded personal NIF in `something`, neither in its repr nor with the cells of each row
    glued, also without non alphanumerics: a NIF split across two cells still counts."""
    texts = [repr(something)]
    if isinstance(something, list):
        texts.extend("".join(str(c) for c in row if c is not None)
                     for row in something if isinstance(row, tuple))
    for text in texts:
        # Drop the backreferences of the replacement in `demo_chat.mask`, which an EXPLAIN shows
        # and which glued read "123456789".
        glued = re.sub(r"[^0-9A-Z]", "", re.sub(r"\\+[0-9]", "", text.upper()))
        for shape in (text.upper(), glued):
            for raw in RAWS:
                assert raw not in shape, (raw, shape[:400])


def _error_of(dsn: str, query: str) -> str:
    """The whole text of a Postgres error."""
    with pytest.raises(errors.Error) as info:
        query_as(dsn, query)
    diag = info.value.diag
    return " | ".join(str(x) for x in (info.value, diag.message_primary, diag.message_detail,
                                       diag.message_hint, diag.context, diag.internal_query))


# --- 1. The database function gives what the page's gives -----------------------------


def _test_link_strings() -> set[str]:
    """Every string of the `parametrize` tables of `tests/web/test_links.py`."""
    strings = set()
    for name in dir(test_links):
        for marker in getattr(getattr(test_links, name), "pytestmark", []):
            if marker.name != "parametrize":
                continue
            for values in marker.args[1]:
                for value in values if isinstance(values, tuple) else (values,):
                    if isinstance(value, str):
                        strings.add(value)
    return strings


#: The strings of the tests without a table, plus: empty, `nif:` prefix, lower case, two NIFs.
OTHERS = (
    "A08435356 y 12345678Z", "nif:Q2866001G", "<b>Q2866001G</b>",
    "a" * 30 + "Q2866001G" + "b" * 25, "plan de MOVILIDAD 2025", "plan de MUNICIPAL 2025",
    "12345678Z y A08435356", "12.345.678-Z", "Q2826000H compra a A08435356",
    "Q2826000H, 12345678Z y A08435356", "nif:Q2826000H", "q2826000h",
    "", " ", "nif:12345678Z", "nif:x1234567l", "NIF:12345678Z", "nif:nif:12345678Z",
    "12345678z", "x1234567l", "y-1234567-l", "z1234567 l", "k1234567a", "m12ab34cd",
    "l12abcd5e", "L12ABCD5E", "LOS 12345678Z Y X1234567L", "12345678Z,X1234567L;K1234567A",
    "12345678Z\nX1234567L", "nif:12.345.678-Z nif:X-1234567-L", "****5678* y 12345678Z",
    "12345678Z*", "*12345678Z", "é12345678Zé", "12345678ZZ", "112345678Z", "K12345678",
    "MAD12345L", "M1234567", "X12345678", "12.34.5678-Z", "12 345 678 Z",
    # Left unmasked on purpose (see `links.py`): both leave them alike.
    "１２３４５６７８Ｚ", "١٢٣٤٥٦٧٨Z", "12\u00a0345\u00a0678Z", "1234\u200b5678Z",
    "12\t345\t678Z", "12\u2013345\u2013678Z", "12345678\u00a0Z",
)


def _random_source(seed: int, count: int) -> list[str]:
    """Random strings of NIF shaped chunks and noise made of the characters that decide an edge."""
    rng = random.Random(seed)
    noise = "0123456789" * 3 + "XYZKLMxyzklmABQTRWÉñéESesNIFDni" + ".- *:nif,**"

    def chunk() -> str:
        d = "".join(rng.choice("0123456789") for _ in range(8))
        s = rng.choice(" -.")
        return rng.choice((
            d + rng.choice("ZTzt"),
            rng.choice("XYZxyz") + d[:7] + rng.choice("Ll"),
            rng.choice("KLMklm") + "".join(rng.choice("0123456789ABab") for _ in range(7))
            + rng.choice("Aa"),
            f"{d[:2]}.{d[2:5]}.{d[5:]}" + rng.choice(("-", "", " ")) + rng.choice("ZYUa"),
            rng.choice("XYZ") + rng.choice(("-", " ", "")) + d[:7] + rng.choice(("-", " ", ""))
            + rng.choice("LUl"),
            "nif:" + d + "Z",
            d + " " + rng.choice("TRWAGMYFPDXBNJZSQVHLCKEUaz"),
            rng.choice("ABQ") + d[:7] + rng.choice("0A"),
            # The ES prefix and groups split by spaces or hyphens, with their neighbours.
            rng.choice(("ES", "es", "Es", "E", "S", "ES ")) + rng.choice((
                d + rng.choice("Zz"), rng.choice("XYZxyz") + d[:7] + "L")),
            rng.choice((d[:2] + s + d[2:5] + s + d[5:], d[:4] + s + d[4:], d[:3] + s + d[3:],
                        d[:2] + s + d[2:5] + s + d[5:] + "0", d[:2] + s + d[2:5] + "-" + d[5:]))
            + rng.choice(("", "-", " ", "--")) + rng.choice("ZYzy€"),
            # Asterisks around, a NIE split after the letter, glued prefixes, a dot before the
            # letter and commas.
            rng.choice(("*", "**", "")) + rng.choice((d + "Z", "X" + d[:7] + "L", "K" + d[:7] + "A"))
            + rng.choice(("*", "**", "")),
            rng.choice("XYZxyz") + rng.choice(" -") + d[:7] + rng.choice(("", "-", " "))
            + rng.choice("LUla"),
            rng.choice(("NIF", "nif", "DNI", "NIE", "ES", "es", "NI", "DN", "ESK"))
            + rng.choice((d + "Z", "X" + d[:7] + "L", rng.choice("KLMklm") + d[:7] + "A")),
            f"{d[:2]}.{d[2:5]}.{d[5:]}" + rng.choice((".", ". ", "..")) + rng.choice("ZA"),
            d + rng.choice((".", ",")) + rng.choice("Za"),
            f"{d[:2]},{d[2:5]},{d[5:]}" + rng.choice(("", "-", " ", ",")) + rng.choice("Ze"),
        ))

    def string() -> str:
        fragments = [chunk() if rng.random() < 0.5
                     else "".join(rng.choice(noise) for _ in range(rng.randrange(12)))
                     for _ in range(rng.randrange(1, 5))]
        return rng.choice(("", " ", "*", "a", "-", ".")).join(fragments)

    return [string() for _ in range(count)]


def _mask_in_the_database(dsn: str, strings) -> list[tuple[str, str]]:
    return query_as(dsn, "SELECT x, demo_chat.mask(x) FROM unnest(%s::text[]) AS x",
                    (list(strings),))


class TestTheDatabaseFunctionIsThePageOne:
    def test_the_strings_of_test_links_and_those_of_the_task(self, base):
        strings = _test_link_strings() | set(OTHERS)
        assert len(strings) > 60          # the extraction from test_links found something
        distinct = [(x, y, mask_persons(x))
                    for x, y in _mask_in_the_database(base["chat"], sorted(strings))
                    if y != mask_persons(x)]
        assert distinct == []

    def test_random_strings(self, base):
        strings = _random_source(18, 8000)
        rows = _mask_in_the_database(base["chat"], strings)
        assert sum(x != y for x, y in rows) > 500          # the random strings did get masked
        assert [(x, y) for x, y in rows if y != mask_persons(x)] == []

    def test_null_is_null(self, base):
        # Python gives "" (an empty cell); a NULL column stays NULL.
        assert query_as(base["chat"], "SELECT demo_chat.mask(NULL)") == [(None,)]

    def test_it_folds_in_the_query(self, base):
        # A single expression `LANGUAGE sql` function is inlined: no call per row.
        plan = query_as(base["chat"], "EXPLAIN (VERBOSE) SELECT beneficiary_nif FROM grants")
        text = "\n".join(f[0] for f in plan)
        assert "regexp_replace" in text and "demo_chat.mask(" not in text


# --- 2. What the chat sees -----------------------------------------------------------


class TestWhatTheChatSees:
    def test_the_nif_of_a_grant(self, base):
        rows = query_as(base["chat"], "SELECT DISTINCT beneficiary_nif FROM grants"
                        " ORDER BY 1")
        assert rows == [("****5678*",), (CIF,)]

    @pytest.mark.parametrize("query", (
        "SELECT reverse(beneficiary_nif) FROM grants",
        "SELECT substr(beneficiary_nif, 1, 4), substr(beneficiary_nif, 5) FROM grants",
        "SELECT left(beneficiary_nif, 2), right(beneficiary_nif, 7) FROM grants",
        "SELECT 'ES' || beneficiary_nif FROM grants",
        "SELECT translate(beneficiary_nif, '0123456789', 'abcdefghij') FROM grants",
        "SELECT regexp_replace(beneficiary_nif, '(.)', '\\1 ', 'g') FROM grants",
        "SELECT string_agg(awardee_nif, '') FROM v_award",
        "SELECT string_agg(reverse(awardee_nif), '-') FROM v_award",
        "SELECT beneficiary_raw, reverse(beneficiary_raw) FROM grants",
        "SELECT reverse(key), reverse(nif) FROM entities",
        "SELECT reverse(entity_key), reverse(name_raw) FROM entity_names",
        "SELECT reverse(preferred_name) FROM entities",
        "SELECT reverse(key) FROM v_metric_beneficiary_dependency",
        "SELECT reverse(key) FROM v_metric_repeated_pairs",
        "SELECT reverse(beneficiary_nif) FROM v_grant_rollup",
        "SELECT string_agg(ascii(c)::text, ' ') FROM grants,"
        " regexp_split_to_table(beneficiary_nif, '') AS c",
        "SELECT encode(convert_to(awardee_nif, 'UTF8'), 'hex') FROM v_award",
    ))
    def test_transformed_does_not_come_out_whole(self, base, query):
        rows = query_as(base["chat"], query)
        assert rows
        _without_raws(rows)

    def test_the_transformed_is_the_transformed_mask(self, base):
        # The md5 the chat sees is that of the mask.
        (md5_seen,), = query_as(base["chat"], "SELECT DISTINCT md5(beneficiary_nif)"
                                             " FROM grants WHERE beneficiary_nif <> %s",
                                (CIF,))
        (md5_dni,), = base["admin"].execute("SELECT md5(%s)", (DNI,)).fetchall()
        assert md5_seen != md5_dni

    def test_the_nie_of_an_awardee(self, base):
        rows = query_as(base["chat"], "SELECT DISTINCT awardee_nif FROM v_award"
                        " WHERE awardee_raw = 'AUTONOMO DE PRUEBA'")
        assert rows == [("****4567*",)]

    def test_search_entities_gives_the_nif_redacted(self, base):
        rows = query_as(base["chat"], "SELECT key, nif, preferred_name"
                        " FROM search_entities('persona de prueba')")
        assert rows == [("nif:****5678*", "****5678*", "PERSONA DE PRUEBA ****5678*")]

    def test_search_awardees_gives_the_nif_redacted(self, base):
        rows = query_as(base["chat"], "SELECT key, nif, name FROM"
                        " search_awardees('autonomo de prueba')")
        assert rows == [("nif:****4567*", "****4567*", "AUTONOMO DE PRUEBA")]

    def test_the_name_with_the_nif_inside(self, base):
        rows = query_as(base["chat"], "SELECT name_raw FROM entity_names"
                        " WHERE entity_key LIKE 'nif:****%'")
        assert rows == [("PERSONA DE PRUEBA ****5678*",)]

    def test_the_metric_keys(self, base):
        for view_name in ("v_metric_beneficiary_dependency", "v_metric_repeated_pairs"):
            keys = {f[0] for f in query_as(base["chat"], f"SELECT key FROM {view_name}")}
            assert "nif:****5678*" in keys and f"nif:{CIF}" in keys, view_name

    def test_a_cif_comes_out_as_it_is(self, base):
        assert query_as(base["chat"], "SELECT nif FROM entities WHERE nif = %s", (CIF,)) == [(CIF,)]
        assert query_as(base["chat"], "SELECT nif FROM search_entities('cruz roja')") == [(CIF,)]

    def test_the_figures_do_not_change(self, base):
        # A view masks text, not numbers.
        query = "SELECT sum(aid_equivalent), count(*) FROM grants"
        assert query_as(base["chat"], query) == base["admin"].execute(query).fetchall()


class TestTheFlatRelations:
    """The relations `demo_roles.sql` writes for the prompt, read by the chat over `with_shapes`:
    every shape of a personal NIF inside a name, and two persons as beneficiary and awardee."""

    @pytest.mark.parametrize("relation", schema.FLAT_RELATIONS)
    def test_no_text_comes_out_whole(self, with_shapes, relation):
        # Each text column as the chat reads it, and as the unmasked view under it holds it.
        admin = with_shapes["admin"]
        texts = [c for (c,) in admin.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum > 0"
            " AND atttypid = 'text'::regtype", (f"demo_flat.{relation}",))]
        assert texts
        leaked = {}
        for column_name in texts:
            raw = {v for (v,) in admin.execute(
                f"SELECT DISTINCT {column_name} FROM demo_flat.{relation}")}
            seen = {v for (v,) in query_as(
                with_shapes["chat"], f"SELECT DISTINCT {column_name} FROM {relation}")}
            if seen != {v if v is None else mask_persons(v) for v in raw}:
                leaked[column_name] = seen
        assert leaked == {}
        rows = query_as(with_shapes["chat"], f"SELECT * FROM {relation}")
        assert rows
        _without_raws([tuple(v for v in row if isinstance(v, str)) for row in rows])

    @pytest.mark.parametrize("query, masked", (
        ("SELECT DISTINCT beneficiary_nif FROM current_grants WHERE {}", "****5678*"),
        ("SELECT beneficiary_nif FROM beneficiary_totals WHERE {}", "****5678*"),
        ("SELECT DISTINCT awardee_nif FROM contract_awards WHERE {}", "****4567*"),
        ("SELECT awardee_nif FROM awardee_totals WHERE {}", "****4567*"),
    ))
    def test_a_person_is_found_by_the_mask_and_never_by_the_nif(self, base, query, masked):
        column_name = "beneficiary_nif" if "beneficiary_nif" in query else "awardee_nif"
        assert query_as(base["chat"], query.format(f"{column_name} = '{masked}'")) == [(masked,)]
        for raw in (DNI, NIE, DNI.lower(), "1234%", "X123%", "%12345678%", "%1234567%"):
            for condition in (f"{column_name} LIKE '{raw}'", f"{column_name} ILIKE '{raw}'"):
                assert query_as(base["chat"], query.format(condition)) == [], condition

    def test_two_persons_with_the_same_mask_stay_apart(self, base):
        # Joined or grouped by the masked NIF, one would get the money and the name of the other.
        admin = base["admin"]
        other = "99945678Z"
        _seed_entity(admin, other, "OTRA PERSONA", "unclassified")
        _seed_grants(admin, [_grant(5, beneficiary_nif=other, beneficiary_raw="OTRA PERSONA",
                                    aid_equivalent=Decimal("7.00"))])
        recompute(admin)
        assert sorted(query_as(
            base["chat"], "SELECT beneficiary, grants FROM beneficiary_totals"
                          " WHERE beneficiary_nif = '****5678*'")) == [
            ("OTRA PERSONA", 1), ("PERSONA DE PRUEBA ****5678*", 3)]
        assert query_as(base["chat"], "SELECT count(*), sum(aid_equivalent) FROM current_grants"
                                      " WHERE beneficiary = 'OTRA PERSONA'") == [(1, Decimal("7.00"))]

    def test_neither_the_rows_nor_the_ties_follow_the_hidden_digits(self, base):
        # By the raw NIF the DNI goes before the NIE, and of two names used once each, the raw
        # order puts `11119999H` first. The mask puts each pair the other way.
        base["admin"].execute(
            "INSERT INTO contracts (document_id, awardee_raw, awardee_nif,"
            " award_amount, row_hash, source_url, parser_version)"
            " VALUES ('BOE-B-2025-9300', '11119999H PEREZ', %s, 1, repeat('c', 64), 'u', 'p'),"
            "        ('BOE-B-2025-9301', '22221111J PEREZ', %s, 1, repeat('d', 64), 'u', 'p')",
            (DNI, DNI))
        base["admin"].execute(
            "INSERT INTO buyers (buyer_nif, department_code, policy_domain, current_contracts,"
            " current_award_amount, spellings) VALUES ('Q2826000H', NULL, 0, 0, 0, 2)")
        base["admin"].execute(
            "INSERT INTO buyer_spellings (buyer_nif, buyer_raw, occurrences) VALUES"
            " ('Q2826000H', '11119999H PEREZ', 1), ('Q2826000H', '22221111J PEREZ', 1)")
        recompute(base["admin"])
        assert query_as(base["chat"], "SELECT buyer FROM buyer_totals") == [("****1111* PEREZ",)]
        rows = query_as(base["chat"], "SELECT awardee_nif, awardee FROM awardee_totals"
                                      " WHERE awardee_nif LIKE '*%'")
        assert rows == [("****4567*", "AUTONOMO DE PRUEBA"), ("****5678*", "****1111* PEREZ")]

    @pytest.mark.parametrize("query", (
        "SELECT awardee_nif FROM contract_awards WHERE notice_id = 'BOE-B-2025-9310'",
        "SELECT awardee_nif FROM v_award WHERE document_id = 'BOE-B-2025-9310'",
        "SELECT awardee_nif FROM v_award WHERE document_id = 'BOE-B-2025-9310'"
        " ORDER BY represents_lot DESC",
    ))
    def test_the_awardees_of_a_lot_do_not_follow_the_hidden_digits(self, base, query):
        # By the raw NIF they go in this order, and `represents_lot` marks the first.
        persons = ("11199999H", "22211111J", "33355555K")
        for number, nif in enumerate(persons):
            base["admin"].execute(
                "INSERT INTO contracts (document_id, awardee_raw, awardee_nif, award_amount,"
                " row_hash, source_url, parser_version)"
                " VALUES ('BOE-B-2025-9310', %s, %s, 1, repeat(%s, 64), 'u', 'p')",
                (f"PERSONA {number}", nif, str(number)))
        base["admin"].commit()
        rows = [nif for (nif,) in query_as(base["chat"], query)]
        assert rows[0] == "****1111*" and sorted(rows) == ["****1111*", "****5555*", "****9999*"]
        if "ORDER BY" not in query:
            assert rows == sorted(rows)

    def test_the_beneficiary_totals_do_not_follow_the_hidden_digits(self, base):
        # By the raw NIF these go first, second and third.
        persons = ("11199999H", "22211111J", "33355555K")
        for number, nif in enumerate(persons, start=20):
            _seed_entity(base["admin"], nif, f"PERSONA {number}", "unclassified")
            _seed_grants(base["admin"], [_grant(number, beneficiary_nif=nif)])
        recompute(base["admin"])
        rows = query_as(base["chat"], "SELECT beneficiary_nif FROM beneficiary_totals"
                                      " WHERE beneficiary LIKE 'PERSONA 2_'")
        assert rows == [("****1111*",), ("****5555*",), ("****9999*",)]

    def test_two_with_one_mask_and_equal_figures_go_by_their_masked_name(self, base):
        # Both NIFs are masked as `****1119*`. The raw NIF and the raw name put the first one first.
        for number, (nif, name) in enumerate((("11111119Z", "11119999H PEREZ"),
                                              ("99911119A", "22221111J PEREZ")), start=30):
            _seed_person(base["admin"], number, nif, name)
        recompute(base["admin"])
        for relation, name in (("beneficiary_totals", "beneficiary"), ("awardee_totals", "awardee")):
            assert query_as(base["chat"], f"SELECT {name} FROM {relation}"
                                          f" WHERE {name} LIKE '% PEREZ'") == [
                ("****1111* PEREZ",), ("****9999* PEREZ",)], relation

    @pytest.mark.parametrize("nifs", ONE_MASK)
    def test_two_alike_to_the_visitor_do_not_go_by_the_hidden_digits(self, base, nifs):
        # Same mask, name and figures: what still tells them apart must give the order.
        for number, nif in enumerate(nifs, start=30):
            _seed_person(base["admin"], number, nif, "PEREZ")
        # The first gets its second contract from another buyer, and the second from the same one.
        for number, nif, buyer in ((32, nifs[0], "Q2826001F"), (33, nifs[1], "Q2826000H")):
            _seed_contracts(base["admin"], [{
                "document_id": f"BOE-B-2025-93{number}", "awardee_nif": nif, "awardee_raw": "PEREZ",
                "buyer_nif": buyer, "award_amount": Decimal("1.00")}])
        recompute(base["admin"])
        ids = [i for (i,) in query_as(
            base["chat"], "SELECT beneficiary_id FROM beneficiary_totals WHERE beneficiary = 'PEREZ'")]
        assert len(ids) == 2 and ids == sorted(ids)
        assert query_as(base["chat"], "SELECT buyers FROM awardee_totals"
                                      " WHERE awardee = 'PEREZ'") == [(1,), (2,)]

    @pytest.mark.parametrize("nifs", ONE_MASK)
    def test_two_awardees_apart_only_in_shared_lots_do_not_go_by_the_hidden_digits(self, base, nifs):
        # Each has two contracts and one euro won alone. The second one shares a lot.
        for number, nif in enumerate(nifs, start=30):
            _seed_person(base["admin"], number, nif, "PEREZ")
        _seed_contracts(base["admin"], [
            {"document_id": "BOE-B-2025-9332", "awardee_nif": nifs[0], "awardee_raw": "PEREZ",
             "award_amount": Decimal("0.00")},
            {"document_id": "BOE-B-2025-9333", "awardee_nif": nifs[1], "awardee_raw": "PEREZ"},
            {"document_id": "BOE-B-2025-9333"}])
        recompute(base["admin"])
        assert query_as(base["chat"], "SELECT contracts, own_amount, buyers, shared_lots"
                                      " FROM awardee_totals WHERE awardee = 'PEREZ'") == [
            (2, Decimal("1.00"), 1, 0), (2, Decimal("1.00"), 1, 1)]

    @pytest.mark.parametrize("nifs", ONE_MASK)
    @pytest.mark.parametrize("first, second, expected", (
        ((("A", 100), ("A", 100)), (("A", 100), ("B", 100)), [(1, 200), (2, 100)]),
        ((("A", 100), ("B", 100)), (("A", 150), ("B", 50)), [(2, 100), (2, 150)]),
    ), ids=("grantors", "main grantor"))
    def test_two_beneficiaries_without_number_do_not_go_by_the_hidden_digits(
            self, base, nifs, first, second, expected):
        # An entity has no `person_id` when its number has several NIFs.
        for number, (nif, grants) in enumerate(zip(nifs, (first, second), strict=True), start=20):
            _seed_entity(base["admin"], nif, "PEREZ", "unclassified")
            _seed_grants(base["admin"], [
                _grant(2 * number + i, beneficiary_nif=nif, level3=body,
                       face_amount=euros, aid_equivalent=euros)
                for i, (body, euros) in enumerate(grants)])
        project_grantors(base["admin"])
        recompute(base["admin"])
        rows = query_as(base["chat"], "SELECT grants, aid_equivalent, grantors, main_grantor_euros"
                                      " FROM beneficiary_totals WHERE beneficiary = 'PEREZ'")
        assert rows == [(2, 200, *figures) for figures in expected]


# --- 3. The others still read the real value -----------------------------------------


class TestTheOthersReadTheValue:
    def test_the_pages(self, base):
        assert (DNI,) in query_as(base["pages"], "SELECT beneficiary_nif FROM grants")
        assert (NIE,) in query_as(base["pages"], "SELECT awardee_nif FROM v_award")
        assert query_as(base["pages"], "SELECT nif FROM search_entities('persona de prueba')"
                     ) == [(DNI,)]

    def test_the_pages_do_not_see_demo_chat(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["pages"], "SELECT * FROM demo_chat.grants")


# --- 4. The relations of public, closed to the chat ----------------------------------


class TestPublicClosedToTheChat:
    @pytest.mark.parametrize("query", (
        "SELECT * FROM public.grants",
        "SELECT * FROM public.contracts",
        "SELECT * FROM public.v_award",
        "SELECT * FROM public.entities",
        'SELECT * FROM "public"."entity_names"',
        "SELECT document_id, day_window FROM public.l0_documents",
        "SELECT public.search_entities('x')",
        "SELECT * FROM public.search_awardees('autonomo')",
        "SELECT public.awardee_key('12345678Z', 'x')",
        "SELECT public.normalize_search('12345678Z')",
        "SELECT 'public.grants'::regclass",
    ))
    def test_naming_public_is_denied(self, base, query):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], query)

    def test_the_search_path(self, base):
        assert query_as(base["chat"], "SHOW search_path") == [("demo_chat",)]
        assert query_as(base["chat"], "SELECT count(*) FROM v_award") == [(3,)]
        (grant_schema,), = query_as(
            base["chat"], "SELECT relnamespace::regnamespace::text FROM pg_class"
                          " WHERE oid = 'grants'::regclass")
        assert grant_schema == "demo_chat"

    @pytest.mark.parametrize("relation", schema.FLAT_RELATIONS)
    def test_the_unmasked_flat_relations_are_denied(self, base, relation):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], f"SELECT * FROM demo_flat.{relation}")
        assert base["admin"].execute(
            "SELECT has_table_privilege(%s, %s, 'SELECT')",
            (schema.CHAT_ROLE, f"demo_flat.{relation}")).fetchone() == (False,)

    def test_over_the_earlier_permissions_none_remains(self, base):
        # A copy configured with an earlier roles file let the chat read `public`. Applying the
        # file again takes it all away but the function its views call.
        admin = base["admin"]
        for statement in (
            "GRANT USAGE ON SCHEMA public TO PUBLIC",
            "GRANT USAGE ON SCHEMA public TO boe_demo_chat",
            "GRANT SELECT ON public.grants, public.contracts TO boe_demo_chat",
            "GRANT SELECT (document_id, day_window) ON public.l0_documents TO boe_demo_chat",
            "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO boe_demo_chat",
        ):
            admin.execute(statement)
        admin.commit()
        apply_roles(admin)
        leftovers = admin.execute(
            "SELECT 'schema' FROM pg_namespace WHERE nspname = 'public'"
            " AND has_schema_privilege('boe_demo_chat', oid, 'USAGE')"
            " UNION ALL SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace"
            " AND has_any_column_privilege('boe_demo_chat', oid, 'SELECT')"
            " UNION ALL SELECT oid::regprocedure::text FROM pg_proc"
            " WHERE pronamespace = 'public'::regnamespace"
            " AND has_function_privilege('boe_demo_chat', oid, 'EXECUTE')").fetchall()
        admin.rollback()
        assert leftovers == [("awardee_key(text,text)",)]

    def test_twice_gives_the_same(self, base):
        apply_roles(base["admin"])
        assert query_as(base["chat"], "SELECT DISTINCT awardee_nif FROM v_award"
                        " ORDER BY 1") == [("****4567*",), ("A08435356",)]
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], "SELECT * FROM public.grants")


# --- 5. The views and wrappers have the shape of what they mask ----------------------


class TestTheShapeIsTheSame:
    def _columns(self, admin, schema_sql: str, relation: str) -> list[tuple]:
        return admin.execute(
            "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_attribute a"
            " WHERE a.attrelid = format('%%I.%%I', %s::text, %s::text)::regclass"
            " AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum",
            (schema_sql, relation),
        ).fetchall()

    @pytest.mark.parametrize("relation", schema.CHAT_RELATIONS)
    def test_every_view_has_the_columns_of_its_relation(self, base, relation):
        # Less the ones the chat does not see, which do exist in its relation.
        public = self._columns(base["admin"], "public", relation)
        outside = schema.NON_CHAT_COLUMNS.get(relation, ())
        assert set(outside) <= {c[0] for c in public}
        assert public and self._columns(base["admin"], "demo_chat", relation) == [
            c for c in public if c[0] not in outside]

    @pytest.mark.parametrize("relation", schema.FLAT_RELATIONS)
    def test_every_flat_view_has_the_columns_of_its_unmasked_one(self, base, relation):
        columns = self._columns(base["admin"], "demo_flat", relation)
        assert columns and self._columns(base["admin"], "demo_chat", relation) == columns

    @pytest.mark.parametrize("query", (
        "SELECT face_amount FROM grants",
        "SELECT sum(c.face_amount) FROM grants c",
        "SELECT award_amount FROM v_award",
        "SELECT sum(a.award_amount) FROM v_award a",
        "SELECT content_hash FROM grants",
        "SELECT row_hash FROM grants",
    ))
    def test_the_chat_does_not_name_the_left_out_columns(self, base, query):
        with pytest.raises(errors.UndefinedColumn):
            query_as(base["chat"], query)

    def test_no_chat_relation_carries_the_hash_of_a_grant_or_a_contract(self, base):
        hashes = {h for row in base["admin"].execute(
            "SELECT content_hash, row_hash FROM public.grants"
            " UNION ALL SELECT row_hash, row_hash FROM public.contracts") for h in row}
        assert len(hashes) == 7     # four grants and three contracts in `base`
        with_hash = [
            r for r in (*schema.CHAT_RELATIONS, *schema.FLAT_RELATIONS)
            if any(hashes & {str(c) for c in row}
                   for row in query_as(base["chat"], f"SELECT * FROM {r}"))]
        assert with_hash == []

    def test_only_the_catalogs_have_a_hash_column_in_the_chat(self, base):
        # The BDNS catalogues name nobody. A new column with `hash` in its name fails here.
        with_hash = {f[0] for f in base["admin"].execute(
            "SELECT table_name FROM information_schema.columns"
            " WHERE table_schema = 'demo_chat' AND column_name LIKE '%hash%'")}
        assert with_hash == set(schema.TAXONOMIES)

    def test_the_definer_still_runs_every_wrapper(self, base):
        # The wrappers read `public` whole as their owner.
        for query in (
            "SELECT count(*) FROM search_entities('persona de prueba')",
            "SELECT count(*) FROM search_awardees('autonomo de prueba')",
            "SELECT count(*) FROM search_calls('convocatoria')",
            "SELECT count(*) FROM search_grantors('ministerio')",
            "SELECT count(*) FROM search_buyers('prueba')",
            "SELECT awardee_key('A08435356', 'x')",
            "SELECT normalize_search('Ñandú')",
        ):
            assert query_as(base["chat"], query), query
        assert query_as(base["chat"], "SELECT count(*) FROM search_calls('convocatoria')"
                     ) != [(0,)]

    def test_demo_chat_has_nothing_else(self, base):
        # Not even `l0_documents`: the day of a notice is `v_published_notice`.
        relations = {f[0] for f in base["admin"].execute(
            "SELECT relname FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace")}
        assert relations == {*schema.CHAT_RELATIONS, *schema.FLAT_RELATIONS}

    def test_a_new_text_column_comes_out_redacted_without_touching_the_file(self, base):
        admin = base["admin"]
        admin.execute("ALTER TABLE public.entity_names ADD COLUMN note text")
        admin.execute("UPDATE public.entity_names SET note = 'contact 12345678Z'")
        admin.commit()
        apply_roles(admin)
        assert set(query_as(base["chat"], "SELECT note FROM entity_names")) == {
            ("contact ****5678*",)}

    @pytest.mark.parametrize("kind", ("jsonb", "text[]", "tsvector"))
    def test_a_column_the_mask_cannot_redact_stops_the_file(self, base, kind):
        # An array, a jsonb or a tsvector would carry a NIF past `mask(text)`.
        admin = base["admin"]
        admin.execute(f"ALTER TABLE public.buyers ADD COLUMN odd {kind}")
        admin.commit()
        with pytest.raises(errors.RaiseException, match="odd"):
            apply_roles(admin)
        admin.rollback()

    def test_a_flat_column_the_mask_cannot_redact_stops_the_file(self, base):
        text = ROLES_SQL.read_text(encoding="utf-8")
        column = "g.call_id, g.call_number,"
        assert text.count(column) == 1
        with pytest.raises(errors.RaiseException, match=r"demo_flat\.current_grants: .*odd"):
            base["admin"].execute(text.replace(column, f"{column} ARRAY[g.beneficiary_nif] AS odd,"))
        base["admin"].rollback()

    @pytest.mark.parametrize("function", schema.FUNCTIONS)
    def test_every_wrapper_has_the_signature_of_its_function(self, base, function):
        query = ("SELECT pg_get_function_arguments(p.oid), pg_get_function_result(p.oid)"
                 " FROM pg_proc p WHERE p.oid = %s::regprocedure")
        public = base["admin"].execute(query, (f"public.{function}",)).fetchall()
        wrapper = base["admin"].execute(query, (f"demo_chat.{function}",)).fetchall()
        assert public and wrapper == public

    @pytest.mark.parametrize("function", schema.FUNCTIONS)
    def test_every_wrapper_is_definer_with_a_fixed_path(self, base, function):
        (definer, volatility, adjustments), = base["admin"].execute(
            "SELECT prosecdef, provolatile, proconfig FROM pg_proc WHERE oid = %s::regprocedure",
            (f"demo_chat.{function}",)).fetchall()
        assert definer and volatility == "s" and adjustments == ["search_path=public, pg_temp"]


# --- 6. What an attacker holding only boe_demo_chat would try ------------------------


class TestTheAttacker:
    """Each attempt to read a whole personal NIF by a way other than a view."""

    @pytest.fixture
    def analyzed(self, base):
        """The database with statistics. The admin does see both NIFs in them, so the test is not
        passing empty."""
        admin = base["admin"]
        admin.commit()
        admin.autocommit = True
        try:
            admin.execute("ANALYZE")
        finally:
            admin.autocommit = False
        everything = repr(admin.execute("SELECT * FROM pg_stats WHERE schemaname = 'public'"
                                  ).fetchall()).upper()
        admin.rollback()
        assert DNI in everything and NIE in everything
        return base

    def test_pg_stats(self, analyzed):
        # The columns of the tables and the index expressions, all outside its view.
        _without_raws(query_as(analyzed["chat"], "SELECT * FROM pg_stats"
                                             " WHERE schemaname NOT IN ('pg_catalog',"
                                             " 'information_schema')"))
        # The catalogue rows only as they are: glued, their numbers spell "12345678" by chance.
        everything = repr(query_as(analyzed["chat"], "SELECT * FROM pg_stats")).upper()
        assert DNI not in everything and NIE not in everything and "12345678" not in everything

    def test_pg_stats_ext(self, analyzed):
        _without_raws(query_as(analyzed["chat"], "SELECT * FROM pg_stats_ext"))
        _without_raws(query_as(analyzed["chat"], "SELECT * FROM pg_stats_ext_exprs"))

    def test_pg_statistic(self, analyzed):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(analyzed["chat"], "SELECT * FROM pg_statistic")

    def test_information_schema(self, base):
        for view_name in ("views", "columns", "routines", "parameters", "check_constraints",
                          "table_privileges", "column_privileges"):
            _without_raws(query_as(base["chat"], f"SELECT * FROM information_schema.{view_name}"))

    def test_the_definitions(self, base):
        _without_raws(query_as(base["chat"], "SELECT pg_get_viewdef(oid) FROM pg_class"
                               " WHERE relkind = 'v'"))
        _without_raws(query_as(base["chat"], "SELECT * FROM pg_views"))
        _without_raws(query_as(base["chat"], "SELECT prosrc, pg_get_functiondef(oid) FROM pg_proc"
                               " WHERE pronamespace IN ('public'::regnamespace,"
                               " 'demo_chat'::regnamespace)"))

    @pytest.mark.parametrize("query", (
        "SELECT * FROM search_entities('persona de prueba')",
        "SELECT * FROM search_entities('12345678Z')",
        "SELECT * FROM search_awardees('autonomo de prueba')",
        "SELECT awardee_key('12345678Z', 'x'), awardee_key(NULL, '12345678Z')",
        "SELECT normalize_search('x1234567l')",
        "SELECT * FROM demo_chat.search_entities('persona')",
    ))
    def test_the_wrappers(self, base, query):
        rows = query_as(base["chat"], query)
        _without_raws(rows)

    def test_a_search_does_not_serve_as_an_oracle(self, base):
        # From ****5678* the attacker knows four digits, and the letter follows from the number:
        # ten candidates here. Searching the raw text, the right one returned the row.
        rows = query_as(base["chat"],
                        "SELECT c FROM generate_series(1230, 1239) AS g,"
                        " LATERAL (SELECT lpad(g::text, 4, '0') || '5678' AS d) AS s,"
                        " LATERAL (SELECT d || substr('TRWAGMYFPDXBNJZSQVHLCKE', d::int %% 23 + 1, 1)"
                        "          AS c) AS x"
                        " WHERE EXISTS (SELECT 1 FROM search_entities(c))", ())
        assert rows == []

    def test_the_order_of_a_wrapper_is_that_of_the_redacted(self, base):
        # By the raw key the DNI would come before the NIE; by the masked one it is the other way.
        # The raw order would tell something about the hidden digits.
        base["admin"].execute(
            "INSERT INTO contracts (document_id, awardee_raw, awardee_nif,"
            " award_amount, row_hash, source_url, parser_version)"
            " VALUES ('BOE-B-2025-9300', 'OTRO AUTONOMO', %s, 1, repeat('c', 64), 'u', 'p'),"
            "        ('BOE-B-2025-9301', 'OTRO AUTONOMO', %s, 1, repeat('d', 64), 'u', 'p')",
            (DNI, DNI))
        base["admin"].commit()
        keys = [f[0] for f in query_as(base["chat"], "SELECT key FROM"
                                                    " search_awardees('autonomo')")]
        assert keys == ["nif:****4567*", "nif:****5678*"]

    @pytest.mark.parametrize("query", (
        # Each filters to the person, so the error comes from that row.
        "SELECT beneficiary_nif::int FROM grants WHERE beneficiary_nif LIKE '*%'",
        "SELECT reverse(beneficiary_nif)::int FROM grants WHERE beneficiary_nif LIKE '*%'",
        "SELECT awardee_nif::numeric FROM v_award WHERE awardee_nif LIKE '*%'",
        "SELECT key::date FROM entities WHERE key LIKE 'nif:*%'",
        # An unclosed JSON: the error context repeats the whole text.
        "SELECT ('[\"' || name_raw || '\"')::jsonb FROM entity_names"
        " WHERE name_raw LIKE '%*%'",
        "SELECT ('<' || beneficiary_raw)::xml FROM grants WHERE beneficiary_raw LIKE '*%'",
        "SELECT nif::int FROM search_entities('persona de prueba')",
        "SELECT ('[\"' || reverse(beneficiary_nif) || '\"')::jsonb FROM grants"
        " WHERE beneficiary_nif LIKE '*%'",
    ))
    def test_an_error_repeats_the_mask(self, base, query):
        text = _error_of(base["chat"], query)
        _without_raws(text)
        assert "****" in text

    def test_explain(self, base):
        for query in (
            "EXPLAIN (ANALYZE, VERBOSE, BUFFERS, FORMAT JSON) SELECT * FROM grants"
            " WHERE beneficiary_nif <> ''",
            "EXPLAIN (ANALYZE, VERBOSE) SELECT * FROM v_award ORDER BY awardee_nif",
            "EXPLAIN (ANALYZE, VERBOSE) SELECT * FROM search_entities('persona de prueba')",
            *(f"EXPLAIN (ANALYZE, VERBOSE) SELECT * FROM {r}" for r in schema.FLAT_RELATIONS),
        ):
            _without_raws(query_as(base["chat"], query))

    def test_explain_of_public_is_denied(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], "EXPLAIN SELECT * FROM public.grants")

    def _copy_of(self, dsn: str, statement: str) -> bytes:
        conn = connect_db(dsn)
        try:
            with conn.cursor() as cur, cur.copy(statement) as copy:
                return b"".join(bytes(chunk) for chunk in copy)
        finally:
            conn.rollback()
            conn.close()

    def test_copy_of_a_query_comes_out_redacted(self, base):
        data = self._copy_of(base["chat"], "COPY (SELECT * FROM grants) TO STDOUT")
        assert b"****5678*" in data
        _without_raws(data)

    @pytest.mark.parametrize("statement, error", (
        ("COPY public.grants TO STDOUT", errors.InsufficientPrivilege),
        ("COPY public.contracts (awardee_nif) TO STDOUT", errors.InsufficientPrivilege),
        ("COPY grants TO STDOUT", errors.WrongObjectType),   # a view cannot be copied
    ))
    def test_copy_of_a_table_is_denied(self, base, statement, error):
        with pytest.raises(error):
            self._copy_of(base["chat"], statement)

    def test_the_queries_of_another_role(self, base):
        # The chat does not see the query text of another role's sessions.
        pages = connect_db(base["pages"])
        try:
            pages.execute(f"SELECT '{DNI}' AS nif, '{NIE}' AS nie").fetchall()
            pages.commit()
            _without_raws(query_as(base["chat"], "SELECT query FROM pg_stat_activity"))
        finally:
            pages.close()

    def test_ts_stat_over_public_is_denied(self, base):
        with pytest.raises(errors.InsufficientPrivilege):
            query_as(base["chat"], "SELECT * FROM ts_stat('SELECT to_tsvector(name_raw)"
                     " FROM public.entity_names')")
        _without_raws(query_as(base["chat"], "SELECT * FROM ts_stat('SELECT to_tsvector(name_raw)"
                               " FROM entity_names')"))

    @pytest.mark.parametrize("statement", (
        "CREATE VIEW demo_chat.intruder AS SELECT 1",
        "CREATE FUNCTION demo_chat.intruder() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE FUNCTION public.intruder() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE FUNCTION pg_temp.intruder() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    ))
    def test_it_creates_nothing_that_a_wrapper_could_call(self, base, statement):
        # A wrapper runs as its owner with `search_path = public, pg_temp`: anything the chat
        # could create there would run as the owner.
        conn = connect_db(base["chat"])
        try:
            conn.execute("SET TRANSACTION READ WRITE")
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute(statement)
        finally:
            conn.rollback()
            conn.close()


# --- 7. The searches also match on the masked text ----------------------------------

#: Each shape the mask covers, inside a name, with a wrong guess that shows the same visible part.
SHAPES = (
    ("12345678Z", "98765678Z"),
    ("12.345.678-Z", "98.765.678-Z"),
    ("X-1234567-L", "X-9874567-L"),
    ("12345678 Z", "98765678 Z"),
    ("K1234567L", "K9874567L"),
    # The ES prefix and groups split by spaces or hyphens.
    ("ES12345678Z", "ES98765678Z"),
    ("ESX1234567L", "ESX9874567L"),
    ("12 345 678-Z", "98 765 678-Z"),
    ("1234 5678Z", "9876 5678Z"),
    # Bold, a split NIE, glued prefixes, a dot before the letter and commas.
    ("**12345678Z**", "**98765678Z**"),
    ("X 1234567L", "X 9874567L"),
    ("ESK1234567Z", "ESK9874567Z"),
    ("NIF12345678Z", "NIF98765678Z"),
    ("12.345.678.Z", "98.765.678.Z"),
    ("12,345,678Z", "98,765,678Z"),
)
#: What would give an oracle over the raw text without `to_tsvector`: pattern and prefix
#: operators and text slicing.
_TEXT_OPERATORS = (
    r"\bLIKE\b", r"\bILIKE\b", r"~", r"\bSIMILAR\b", r"\bstrpos\(", r"\bposition\(",
    r"\bregexp_", r"\bsimilarity\(", r"%>", r"<%", r"\bstarts_with\(", r"\^@",
    r"\bleft\(", r"\bright\(", r"\bsubstr", r"\bsplit_part\(")

#: The unmasked text or NIF columns of the tables the wrappers read. None may be an operand of a
#: comparison, only an argument of `demo_chat.mask(...)`.
_RAW_COLUMNS = (r"(?:\w+\.)?(?:name_raw|preferred_name|buyer_raw|awardee_raw|"
                r"call_title|co_official_description|level[123]_raw|\w+_nif)")


def _operators_over_the_raw(body: str) -> list[str]:
    """The forbidden operators found in the body of a wrapper, its whitespace collapsed."""
    found = [o for o in _TEXT_OPERATORS if re.search(o, body, re.IGNORECASE)]
    comparison = r"(?:=|<>|!=|\bIN\b|\bBETWEEN\b|<=|>=|<|>)"
    for pattern in (rf"\b{_RAW_COLUMNS}\s*{comparison}", rf"{comparison}\s*{_RAW_COLUMNS}\b"):
        if re.search(pattern, body, re.IGNORECASE):
            found.append("comparison of a raw column")
    return found


@pytest.mark.parametrize("body", (
    "WHERE c.awardee_raw = text", "WHERE text = c.awardee_nif",
    "WHERE g.buyer_raw IN ('x')", "WHERE n.name_raw <> text",
    "WHERE starts_with(c.call_title, text)", "WHERE c.call_title ^@ text",
    "WHERE left(c.call_title, 3) = 'abc'", "WHERE substr(c.name_raw, 1, 2) = 'ab'",
    "WHERE c.call_title LIKE 'a%'", "WHERE c.name_raw ~ 'a'"))
def test_the_operator_check_sees_what_it_forbids(body):
    assert _operators_over_the_raw(body)


@pytest.mark.parametrize("body", (
    "WHERE to_tsvector('spanish', public.normalize_search(demo_chat.mask(c.name_raw))) "
    "@@ plainto_tsquery('spanish', text)",
    "JOIN public.grantor_spellings g ON g.grantor_id = c.id",
    "WHERE e.key IN (SELECT entity_key FROM by_spelling)",
    "LEFT JOIN public.entities e ON e.key = g.entity_key"))
def test_the_operator_check_lets_the_body_of_a_wrapper_through(body):
    assert _operators_over_the_raw(body) == []


#: The five searches.
SEARCHES = ("search_entities", "search_awardees", "search_calls",
            "search_grantors", "search_buyers")


@pytest.fixture
def with_shapes(base):
    """Each shape of `SHAPES` inside a text each of the five searches reads."""
    conn = base["admin"]
    for i, (shape, _) in enumerate(SHAPES):
        if "*" in shape:
            continue        # entity names cannot hold a `*` (CHECK)
        cif = f"B968637{i:02d}"
        _seed_entity(conn, cif, f"MARCA {shape}", "unclassified")
        conn.execute("INSERT INTO entity_names (entity_key, name_raw, source, occurrences)"
                     " VALUES (%s, %s, 'bdns', 2)", ("nif:" + cif, f"OTRA MARCA {shape}"))
    _seed_grants(conn, [
        _grant(10 + i, call_title=f"MARCA {shape}", call_id=100 + i)
        for i, (shape, _) in enumerate(SHAPES)
    ])
    _seed_contracts(conn, [
        {"document_id": f"BOE-B-2025-95{i:02d}", "row_hash": f"{9_500 + i:064x}",
         "awardee_raw": f"MARCA {shape}", "awardee_nif": f"A084353{i:02d}"}
        for i, (shape, _) in enumerate(SHAPES)
    ] + [
        # No complete NIF: the other branch of search_awardees, one row per award.
        {"document_id": "BOE-B-2025-9590", "row_hash": f"{9_590:064x}",
         "awardee_raw": "ANONIMA DE PRUEBA", "awardee_nif": None},
        {"document_id": "BOE-B-2025-9591", "row_hash": f"{9_591:064x}",
         "awardee_raw": "ANONIMA DE PRUEBA", "awardee_nif": "****5678*"},
    ])
    conn.execute("INSERT INTO buyers (buyer_nif, department_code, policy_domain,"
                 " current_contracts, current_award_amount, spellings)"
                 " VALUES ('Q2826000H', NULL, 0, 0, 0, %s)", (len(SHAPES),))
    for shape, _ in SHAPES:
        conn.execute("INSERT INTO buyer_spellings (buyer_nif, buyer_raw, occurrences)"
                     " VALUES ('Q2826000H', %s, 1)", (f"MARCA {shape}",))
        conn.execute("INSERT INTO grantor_spellings (grantor_id, level1_raw, level2_raw,"
                     " occurrences) SELECT min(id), 'ESTADO', %s, 1 FROM grantors",
                     (f"MARCA {shape}",))
    conn.commit()
    return base


def _rows(dsn_or_conn, function: str, text: str) -> list[tuple]:
    query = f"SELECT * FROM {function}(%s)"
    if isinstance(dsn_or_conn, str):
        return query_as(dsn_or_conn, query, (text,))
    return dsn_or_conn.execute(query, (text,)).fetchall()


def _redacted(rows: list[tuple]) -> list[tuple]:
    return [tuple(mask_persons(c) if isinstance(c, str) else c for c in f)
            for f in rows]


#: Each search with each shape it can store; `search_entities` cannot hold a `*`.
GUESSES = [(function, shape, wrong) for shape, wrong in SHAPES for function in SEARCHES
           if not ("*" in shape and function == "search_entities")]


class TestTheSearchesMatchOnTheRedacted:
    @pytest.mark.parametrize(("function", "shape", "wrong"), GUESSES)
    def test_the_right_guess_and_the_wrong_one_give_the_same(self, with_shapes, function, shape, wrong):
        # Over the raw text the right guess matches and the wrong one does not. Without the
        # masked text the wrapper would be an oracle for this shape.
        admin = with_shapes["admin"]
        assert _rows(admin, f"public.{function}", f"marca {shape}")
        assert not _rows(admin, f"public.{function}", f"marca {wrong}")
        right = _rows(with_shapes["chat"], function, f"marca {shape}")
        assert right == _rows(with_shapes["chat"], function, f"marca {wrong}")
        assert right == []

    @pytest.mark.parametrize("function", SEARCHES)
    def test_it_never_matches_the_raw(self, base, function):
        # Matching the raw text first and checking the masked one afterwards leaks through time:
        # only the right guess does the second check. So each `to_tsvector` is over the mask.
        body = base["admin"].execute(
            "SELECT prosrc FROM pg_proc WHERE oid = %s::regprocedure",
            (f"demo_chat.{function}(text)",)).fetchone()[0]
        body = re.sub(r"\s+", " ", body)
        calls = re.findall(r"to_tsvector\(([^,]*), ([^(]*)\(([^(]*)\(", body)
        assert calls
        assert set(calls) == {("'spanish'", "public.normalize_search", "demo_chat.mask")}

    @pytest.mark.parametrize("function", SEARCHES)
    def test_it_does_not_compare_the_raw_with_any_other_operator(self, base, function):
        # The test above only sees `to_tsvector`: an ILIKE or a strpos over the raw text would
        # be an oracle too. The one exception, `awardee_nif NOT LIKE '%*%'`, says whether the BOE
        # published the NIF masked, not its hidden digits.
        body = base["admin"].execute(
            "SELECT prosrc FROM pg_proc WHERE oid = %s::regprocedure",
            (f"demo_chat.{function}(text)",)).fetchone()[0]
        body = re.sub(r"\s+", " ", body).replace("c.awardee_nif NOT LIKE '%*%'", "")
        assert body.count("@@") == body.count("to_tsvector(")
        assert _operators_over_the_raw(body) == []

    @pytest.mark.parametrize(("table_name", "index", "expression", "condition"), (
        ("entity_names", "entity_names_masked_search_idx", "name_raw", ""),
        ("entities", "entities_masked_search_idx", "preferred_name", ""),
        ("grantor_spellings", "grantor_spellings_masked_search_idx",
         "level1_raw || ' ' || coalesce(level2_raw, '') || ' ' || coalesce(level3_raw, '')", ""),
        ("buyer_spellings", "buyer_spellings_masked_search_idx", "buyer_raw", ""),
        ("grants", "grants_masked_search_idx",
         "call_title || ' ' || coalesce(co_official_description, '')", "valid_to IS NULL AND "),
        ("contracts", "contracts_masked_search_idx", "awardee_raw", "valid_to IS NULL AND "),
    ))
    def test_every_redacted_index_serves_its_search(self, base, table_name, index, expression,
                                                    condition):
        # If the expression of an index and of its wrapper differ, the search scans the table:
        # slower, not less safe.
        admin = base["admin"]
        try:
            # On tables of few rows the planner prefers a partial btree, so the other indexes are
            # marked invalid inside this transaction, which is rolled back.
            admin.execute("SET LOCAL enable_seqscan = off")
            admin.execute(
                "UPDATE pg_index SET indisvalid = false"
                " WHERE indrelid = %s::regclass AND indexrelid <> %s::regclass",
                (f"public.{table_name}", f"public.{index}"))
            plan = "\n".join(f[0] for f in admin.execute(
                f"EXPLAIN SELECT 1 FROM public.{table_name} WHERE {condition}"
                f"to_tsvector('spanish', public.normalize_search(demo_chat.mask({expression})))"
                " @@ plainto_tsquery('spanish', public.normalize_search('marca'))"))
        finally:
            admin.rollback()
        assert index in plan, plan

    @pytest.mark.parametrize(("function", "text"), (
        ("search_entities", "marca"), ("search_entities", "persona de prueba"),
        ("search_entities", "cruz roja"),
        ("search_awardees", "marca"), ("search_awardees", "autonomo"),
        ("search_awardees", "suministros"), ("search_awardees", "anonima"),
        ("search_calls", "marca"), ("search_calls", "convocatoria"),
        ("search_grantors", "marca"), ("search_grantors", "ministerio"),
        ("search_buyers", "marca"),
    ))
    def test_without_digits_the_search_is_the_public_one_redacted(self, with_shapes, function,
                                                                  text):
        # The five copy the body of their `public` function: this sees a migration that changes it.
        public = _redacted(_rows(with_shapes["admin"], f"public.{function}", text))
        assert public
        chat = _rows(with_shapes["chat"], function, text)
        assert sorted(chat, key=repr) == sorted(public, key=repr)
