"""`boe_agent.db.dossier`: the dossier of an entity, read in one snapshot.

Everything is seeded, because no entity of the development database is in both
ledgers, so "two totals and no sum" can only be falsified on seeded rows. Each
entity has its own `person_id`, or `project_entities` would share the rows without a
NIF between them. Seeds are committed before reading, since `read_several` refuses an
open transaction. 1234.56 and 7000.00 are chosen so 8234.56 cannot appear by chance.
"""

from decimal import Decimal

import pytest

from boe_agent.db import entities, dossier
from boe_agent.db.migrations import IncompleteSchema
from boe_agent.domain.dossier_input import Nif, Text
from tests.support.stored_figures import recompute, remove
from tests.db.test_views import (
    _seed_grants,
    _seed_contracts,
    _seed_boe_observation,
    _seed_swept_window,
)

pytestmark = pytest.mark.db

NIF_BOTH = "A08435356"  # grants and contracts
NIF_BOE_ONLY = "A78053147"  # contracts only, no row in `entities`
NIF_OTHER = "B12345674"


def _grant(i: int, **changes) -> dict:
    """A current grant with its own id, hashes and code: `_seed_grants` numbers from 0 on
    each call."""
    base = {
        "id": 910_000 + i,
        "grant_code": f"F{910_000 + i}",
        "content_hash": f"{910_000 + i:064x}",
        "row_hash": f"{910_000 + i:064x}",
    }
    base.update(changes)
    return base


def _contract(i: int, **changes) -> dict:
    base = {"document_id": f"BOE-B-2025-{91_000 + i}", "row_hash": f"{91_000 + i:064x}"}
    base.update(changes)
    return base


@pytest.fixture
def conn(migrated_connection):
    return migrated_connection


def _assert_every_dossier_is_that_of_the_view(conn, *without_grants: str) -> None:
    """Each key of `v_grant_key` gets in its dossier the grants the view gives it: the tally, the
    money and both breakdowns. The keys in `without_grants` get none."""
    per_grantor = conn.execute(
        "SELECT key, level1, level2, level3, count(*), sum(aid_equivalent) FROM v_grant_key"
        " GROUP BY key, level1, level2, level3").fetchall()
    per_call = conn.execute(
        "SELECT key, call_id, call_title, count(*), sum(aid_equivalent) FROM v_grant_key"
        " GROUP BY key, call_id, call_title").fetchall()
    conn.rollback()
    keys = {row[0] for row in per_grantor}
    assert keys and not keys & set(without_grants)
    for key in sorted(keys | set(without_grants)):
        f = dossier.read_dossier(conn, key)
        grantors = {row[1:] for row in per_grantor if row[0] == key}
        assert set(f.grants.by_grantor) == grantors, key
        assert len(f.grants.by_grantor) == len(grantors), key
        assert set(f.grants.by_call) == {row[1:] for row in per_call if row[0] == key}, key
        assert (f.grants.n, f.grants.aid_equivalent) == (
            sum(row[-2] for row in grantors), sum((row[-1] for row in grantors), Decimal(0))), key


@pytest.fixture
def seeded(conn):
    """One entity in both ledgers, another only in grants, a contract with the NIF in lower
    case and an `idp:` entity without a NIF."""
    _seed_grants(
        conn,
        [
            _grant(0, beneficiary_nif=NIF_BOTH, person_id=1001,
                   beneficiary_raw=f"{NIF_BOTH} EMPRESA DE PRUEBA SA",
                   aid_equivalent=Decimal("1000.00"), face_amount=Decimal("1000.00"),
                   level1="ESTADO", level2="MINISTERIO A", level3="DG A",
                   call_id=11, call_title="CONVOCATORIA ONCE",
                   grant_date="2025-01-10"),
            _grant(1, beneficiary_nif=NIF_BOTH, person_id=1001,
                   beneficiary_raw=f"{NIF_BOTH} EMPRESA DE PRUEBA SA",
                   aid_equivalent=Decimal("234.56"), face_amount=Decimal("234.56"),
                   level1="LOCAL", level2="AYUNTAMIENTO B", level3="AYUNTAMIENTO B",
                   call_id=12, call_title="CONVOCATORIA DOCE",
                   grant_date="2025-01-20"),
            _grant(2, beneficiary_nif=NIF_OTHER, person_id=1002,
                   beneficiary_raw=f"{NIF_OTHER} OTRA ENTIDAD",
                   aid_equivalent=Decimal("50.00"), face_amount=Decimal("50.00")),
            _grant(3, beneficiary_nif=None, person_id=1003,
                   beneficiary_raw="ASOCIACION SIN NIF",
                   aid_equivalent=Decimal("75.00"), face_amount=Decimal("75.00")),
        ],
    )
    _seed_contracts(
        conn,
        [
            _contract(0, awardee_nif=NIF_BOTH, awardee_raw="EMPRESA DE PRUEBA, S.A.",
                      award_amount=Decimal("4000.00"), lot="1"),
            _contract(1, awardee_nif=NIF_BOTH.lower(), awardee_raw="Empresa de Prueba SA",
                      award_amount=Decimal("3000.00"), lot=None),
            _contract(2, awardee_nif=NIF_BOE_ONLY, awardee_raw="SOLO BOE, S.A.U",
                      award_amount=Decimal("2157000.00")),
        ],
    )
    entities.project_entities(conn)
    conn.commit()
    return conn


class TestTwoTotalsNeverASum:
    def test_each_ledger_brings_its_total(self, seeded):
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        assert (f.grants.n, f.grants.aid_equivalent) == (2, Decimal("1234.56"))
        assert (f.contracts.n, f.contracts.own_amount) == (2, Decimal("7000.00"))

    def test_no_field_keeps_the_sum(self, seeded):
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        total_sum = Decimal("8234.56")

        def field_values(value):
            if hasattr(value, "__dataclass_fields__"):
                for name in value.__dataclass_fields__:
                    yield from field_values(getattr(value, name))
            elif isinstance(value, tuple):
                for item in value:
                    yield from field_values(item)
            else:
                yield value

        assert total_sum not in list(field_values(f))


class TestResolve:
    def test_a_nif_queries_nothing(self):
        assert dossier.resolve(None, Nif("Q2866001G")) == dossier.UniqueKey("nif:Q2866001G")

    def test_zero_one_and_several(self, seeded):
        assert dossier.resolve(seeded, Text("zorzalera")) == dossier.NothingFound()
        assert dossier.resolve(seeded, Text("otra entidad")) == dossier.UniqueKey(f"nif:{NIF_OTHER}")

    def test_several_never_chooses(self, conn):
        _seed_grants(
            conn,
            [
                _grant(i, beneficiary_nif=nif, person_id=2000 + i,
                       beneficiary_raw=f"{nif} FUNDACION ZORZALERA {i}")
                for i, nif in enumerate(["A08435356", "B12345674", "Q2866001G"])
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        r = dossier.resolve(conn, Text("zorzalera"))
        assert isinstance(r, dossier.Candidates)
        assert r.total == 3 and len(r.rows) == 3
        assert {row[0] for row in r.rows} == {"nif:A08435356", "nif:B12345674", "nif:Q2866001G"}
        assert all(len(row) == 6 for row in r.rows)

    def test_more_than_twenty_are_cut_and_the_tally_is_the_true_one(self, conn):
        nifs = [f"B{n:07d}{'ABCDEFGHIJ'[n % 10]}" for n in range(1_000_000, 1_000_025)]
        _seed_grants(
            conn,
            [
                _grant(i, beneficiary_nif=nif, person_id=3000 + i,
                       beneficiary_raw=f"{nif} COOPERATIVA ZORZALERA")
                for i, nif in enumerate(nifs)
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        r = dossier.resolve(conn, Text("zorzalera"))
        assert r.total == 25 and len(r.rows) == dossier.MAX_CANDIDATES == 20


class TestAnEntityWithoutNif:
    def test_it_does_not_apply_and_does_not_query_contracts(self, seeded, monkeypatch):
        views = []
        original = dossier.read_several

        def spy(conn, *, tables, queries):
            views.extend(queries.keys())
            return original(conn, tables=tables, queries=queries)

        monkeypatch.setattr(dossier, "read_several", spy)
        f = dossier.read_dossier(seeded, "idp:1003")
        assert f.contracts == dossier.NotApplicable()
        assert f.grants.n == 1
        assert not any("contracts" in name or name == "boe_spellings" for name in views)


class TestContracts:
    def test_a_lowercase_nif_in_the_boe_appears(self, seeded):
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        assert {row[0] for row in f.contracts.by_notice} == {"BOE-B-2025-91000", "BOE-B-2025-91001"}

    def test_contracts_only_has_a_dossier(self, seeded):
        assert dossier.resolve(seeded, Nif(NIF_BOE_ONLY)) == dossier.UniqueKey(f"nif:{NIF_BOE_ONLY}")
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOE_ONLY}")
        assert f.header == dossier.Header(f"nif:{NIF_BOE_ONLY}", None, None)
        assert f.grants.n == 0
        assert (f.contracts.n, f.contracts.own_amount) == (1, Decimal("2157000.00"))
        assert f.boe_spellings == (("SOLO BOE, S.A.U", 1),)
        assert not f.is_empty

    def test_no_ledger(self, seeded):
        assert dossier.read_dossier(seeded, "nif:Q2866001G").is_empty


class TestASharedLot:
    """The dossier of a NIF with a lot of its own and a shared one: `n` counts both awards,
    `own_amount` only the lot it won alone, and the shared one goes apart with the lot's
    amount. A sum over rows would give 9500.00."""

    NIF_PARTNER = NIF_OTHER

    @pytest.fixture
    def with_a_shared_lot(self, conn):
        _seed_contracts(
            conn,
            [
                _contract(0, awardee_nif=NIF_BOTH, awardee_raw="EMPRESA DE PRUEBA, S.A.",
                          award_amount=Decimal("500.00"), lot="1",
                          buyer_nif="Q2826000H", buyer_raw="ORGANO UNO"),
                _contract(1, awardee_nif=NIF_BOTH, awardee_raw="EMPRESA DE PRUEBA, S.A.",
                          award_amount=Decimal("9000.00"), lot="1",
                          buyer_nif="Q2801660H", buyer_raw="ORGANO DOS"),
                _contract(1, awardee_nif=self.NIF_PARTNER, awardee_raw="SOCIO, S.L.",
                          award_amount=Decimal("9000.00"), lot="1",
                          buyer_nif="Q2801660H", buyer_raw="ORGANO DOS",
                          row_hash=f"{91_099:064x}"),
            ],
        )
        conn.commit()
        return conn

    def test_n_counts_each_award_and_the_money_is_own(self, with_a_shared_lot):
        f = dossier.read_dossier(with_a_shared_lot, f"nif:{NIF_BOTH}")
        assert (f.contracts.n, f.contracts.notices) == (2, 2)
        assert f.contracts.own_amount == Decimal("500.00")

    def test_the_shared_lot_goes_apart_with_the_lot_amount(self, with_a_shared_lot):
        f = dossier.read_dossier(with_a_shared_lot, f"nif:{NIF_BOTH}")
        assert f.contracts.shared == (("BOE-B-2025-91001", "1", 2, Decimal("9000.00")),)

    def test_the_partner_sees_the_same_lot_and_has_no_own_money(self, with_a_shared_lot):
        f = dossier.read_dossier(with_a_shared_lot, f"nif:{self.NIF_PARTNER}")
        assert (f.contracts.n, f.contracts.own_amount) == (1, Decimal("0"))
        assert f.contracts.shared == (("BOE-B-2025-91001", "1", 2, Decimal("9000.00")),)

    def test_own_money_sorts_first_and_the_null_last(self, with_a_shared_lot):
        # `DESC` sorts NULL first: without `NULLS LAST` the shared lot would head both lists.
        f = dossier.read_dossier(with_a_shared_lot, f"nif:{NIF_BOTH}")
        assert [(row[0], row[2]) for row in f.contracts.by_notice] == [
            ("BOE-B-2025-91000", Decimal("500.00")),
            ("BOE-B-2025-91001", None),
        ]
        assert [(row[0], row[3]) for row in f.contracts.by_buyer] == [
            ("Q2826000H", Decimal("500.00")),
            ("Q2801660H", None),
        ]

    def test_without_shared_lots_the_block_is_empty(self, seeded):
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        assert f.contracts.shared == ()


class TestTheGrantsAreThoseOfTheDimension:
    def test_a_row_without_nif_with_the_person_id_of_a_nif_is_of_that_nif(self, conn):
        _seed_grants(
            conn,
            [
                _grant(0, beneficiary_nif=NIF_OTHER, person_id=4001,
                       beneficiary_raw=f"{NIF_OTHER} OTRA ENTIDAD",
                       aid_equivalent=Decimal("10.00"), face_amount=Decimal("10.00")),
                _grant(1, beneficiary_nif=None, person_id=4001,
                       beneficiary_raw="OTRA ENTIDAD",
                       aid_equivalent=Decimal("5.00"), face_amount=Decimal("5.00")),
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        f = dossier.read_dossier(conn, f"nif:{NIF_OTHER}")
        assert (f.grants.n, f.grants.aid_equivalent) == (2, Decimal("15.00"))

    def test_a_row_without_nif_is_of_the_nif_the_dimension_already_kept(self, conn):
        # The NIF that matched the `person_id` is no longer current, but the dimension keeps
        # it, so the row without a NIF stays under `nif:`.
        _seed_grants(
            conn,
            [
                _grant(0, beneficiary_nif=NIF_OTHER, person_id=4101,
                       beneficiary_raw=f"{NIF_OTHER} OTRA ENTIDAD",
                       aid_equivalent=Decimal("10.00"), face_amount=Decimal("10.00")),
                _grant(1, beneficiary_nif=None, person_id=4101,
                       beneficiary_raw="OTRA ENTIDAD",
                       aid_equivalent=Decimal("5.00"), face_amount=Decimal("5.00")),
                # Ballast: without it, closing one of two rows trips `ShrunkDimension` (80%).
                *(
                    _grant(2 + i, beneficiary_nif=f"B{4_200_000 + i:07d}A",
                           person_id=4200 + i,
                           beneficiary_raw=f"B{4_200_000 + i:07d}A LASTRE {i}")
                    for i in range(10)
                ),
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        conn.execute("UPDATE grants SET valid_to = now() WHERE id = %s", (910_000,))
        with pytest.warns(entities.SlumpedEntity):  # 1 of its 2 rows goes
            entities.project_entities(conn)
        conn.commit()
        f = dossier.read_dossier(conn, f"nif:{NIF_OTHER}")
        assert (f.grants.n, f.grants.aid_equivalent) == (1, Decimal("5.00"))
        assert dossier.read_dossier(conn, "idp:4101").grants.n == 0
        _assert_every_dossier_is_that_of_the_view(conn, "idp:4101")

    def test_under_nif_person_id_drift_dossier_and_dimension_separate(self, conn):
        """A known limit, pinned here. With one NIF seen under two `person_id`s the dimension
        keeps the smaller one and the old link is stored nowhere, so the dossier's SQL gives
        the row without a NIF to `idp:4305`: `nif:X` counts 1 where its `occurrences` add
        to 2."""
        _seed_grants(
            conn,
            [
                _grant(0, beneficiary_nif=NIF_OTHER, person_id=4305,
                       beneficiary_raw=f"{NIF_OTHER} OTRA ENTIDAD",
                       aid_equivalent=Decimal("10.00"), face_amount=Decimal("10.00")),
                _grant(1, beneficiary_nif=None, person_id=4305,
                       beneficiary_raw="OTRA ENTIDAD",
                       aid_equivalent=Decimal("5.00"), face_amount=Decimal("5.00")),
            ],
        )
        entities.project_entities(conn)
        conn.commit()
        conn.execute("UPDATE grants SET valid_to = now() WHERE id = %s", (910_000,))
        _seed_grants(
            conn,
            [_grant(2, beneficiary_nif=NIF_OTHER, person_id=4303,
                    beneficiary_raw=f"{NIF_OTHER} OTRA ENTIDAD",
                    aid_equivalent=Decimal("20.00"), face_amount=Decimal("20.00"))],
        )
        with pytest.warns(entities.NifPersonIdDrift, match="several person_ids"):
            entities.project_entities(conn)
        conn.commit()
        stored = conn.execute(
            "SELECT person_id FROM entities WHERE key = %s", (f"nif:{NIF_OTHER}",)
        ).fetchone()
        occurrences = conn.execute(
            "SELECT sum(occurrences) FROM entity_names WHERE entity_key = %s",
            (f"nif:{NIF_OTHER}",),
        ).fetchone()[0]
        conn.rollback()
        assert stored == (4303,) and occurrences == 2

        of_x = dossier.read_dossier(conn, f"nif:{NIF_OTHER}")
        assert (of_x.grants.n, of_x.grants.aid_equivalent) == (1, Decimal("20.00"))
        of_idp = dossier.read_dossier(conn, "idp:4305")
        assert of_idp.header == dossier.Header("idp:4305", None, None)
        assert (of_idp.grants.n, of_idp.grants.aid_equivalent) == (1, Decimal("5.00"))
        _assert_every_dossier_is_that_of_the_view(conn)

    def test_the_tally_of_each_dossier_is_the_sum_of_its_times(self, seeded):
        # A row without a NIF under the `person_id` of `NIF_OTHER`: without it, filtering by
        # `beneficiary_nif` would give the same counts.
        _seed_grants(
            seeded,
            [_grant(10, beneficiary_nif=None, person_id=1002,
                    beneficiary_raw="OTRA ENTIDAD SIN NIF")],
        )
        entities.project_entities(seeded)
        seeded.commit()
        keys = [row[0] for row in seeded.execute("SELECT key FROM entities").fetchall()]
        seeded.rollback()
        assert keys
        for key in keys:
            occurrences = seeded.execute(
                "SELECT coalesce(sum(occurrences), 0) FROM entity_names"
                " WHERE entity_key = %s AND source = %s",
                (key, entities.SOURCE),
            ).fetchone()[0]
            seeded.rollback()
            assert dossier.read_dossier(seeded, key).grants.n == occurrences, key

    def test_every_dossier_is_that_of_v_grant_key(self, seeded):
        """The dossier carries its own SQL copy of the rule that `v_grant_key` also writes, and
        the metrics read the view. The row without a NIF tells the rule apart from a filter
        on `beneficiary_nif`."""
        _seed_grants(
            seeded,
            [_grant(10, beneficiary_nif=None, person_id=1002,
                    beneficiary_raw="OTRA ENTIDAD SIN NIF",
                    aid_equivalent=Decimal("3.50"), face_amount=Decimal("3.50"))],
        )
        entities.project_entities(seeded)
        seeded.commit()
        by_key = seeded.execute(
            "SELECT key, count(*), sum(aid_equivalent) FROM v_grant_key"
            " GROUP BY key").fetchall()
        seeded.rollback()
        assert (f"nif:{NIF_OTHER}", 2, Decimal("53.50")) in by_key
        for key, n, euros in by_key:
            f = dossier.read_dossier(seeded, key)
            assert (f.grants.n, f.grants.aid_equivalent) == (n, euros), key

    def test_grant_spellings_bring_no_boe_spelling(self, seeded):
        # Nothing writes `source = 'boe'` today; the row is inserted to show
        # `grant_spellings` filters it.
        seeded.execute(
            "INSERT INTO entity_names (entity_key, name_raw, source, occurrences)"
            " VALUES (%s, %s, 'boe', 1)",
            (f"nif:{NIF_BOTH}", "GRAFIA INTRUSA DEL BOE"),
        )
        seeded.commit()
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        assert "GRAFIA INTRUSA DEL BOE" not in [name for name, _ in f.grant_spellings]


class TestTheGrantsAreFoundFromTheKey:
    """The dossier starts from the NIF or the `person_id` inside its key and reads the grants
    through indexes. Each branch of the rule is compared with `v_grant_key`, which works the key
    out for every grant."""

    def test_a_person_id_with_two_nifs_gives_its_rows_without_one_to_the_smaller(self, conn):
        smaller, larger = sorted((NIF_BOTH, NIF_OTHER))
        _seed_grants(
            conn,
            [
                _grant(0, beneficiary_nif=larger, person_id=4401,
                       aid_equivalent=Decimal("10.00"), face_amount=Decimal("10.00")),
                _grant(1, beneficiary_nif=smaller, person_id=4401,
                       aid_equivalent=Decimal("20.00"), face_amount=Decimal("20.00")),
                _grant(2, beneficiary_nif=None, person_id=4401,
                       aid_equivalent=Decimal("5.00"), face_amount=Decimal("5.00")),
                _grant(3, beneficiary_nif=None, person_id=4402,
                       aid_equivalent=Decimal("7.00"), face_amount=Decimal("7.00")),
            ],
        )
        conn.commit()
        of_smaller = dossier.read_dossier(conn, f"nif:{smaller}")
        assert (of_smaller.grants.n, of_smaller.grants.aid_equivalent) == (2, Decimal("25.00"))
        of_larger = dossier.read_dossier(conn, f"nif:{larger}")
        assert (of_larger.grants.n, of_larger.grants.aid_equivalent) == (1, Decimal("10.00"))
        _assert_every_dossier_is_that_of_the_view(conn, "idp:4401")

    @pytest.mark.parametrize("key", [
        "idp:", "idp:abc", "idp:01003", "idp:+1003", "idp: 1003", "idp:-1003", "nif:", "1003",
        NIF_BOTH, f"NIF:{NIF_BOTH}", f"nif:{NIF_BOTH.lower()}", f"idp:{NIF_BOTH}",
    ])
    def test_a_key_no_grant_has_reads_none(self, seeded, key):
        f = dossier.read_dossier(seeded, key)
        assert (f.grants.n, f.grants.by_grantor, f.grants.by_call) == (0, (), ())

    def test_the_seeded_keys_are_those_of_the_view(self, seeded):
        _assert_every_dossier_is_that_of_the_view(seeded, "idp:1001", f"nif:{NIF_BOE_ONLY}")

    def test_it_reads_grants_through_indexes_and_never_whole(self, conn):
        """3,000 grants of 300 NIFs and 30 without one, analyzed so that the planner chooses by
        its estimates."""
        _seed_grants(conn, [
            _grant(i, beneficiary_nif=f"A{i % 300:08d}", person_id=7000 + i % 300)
            for i in range(3_000)
        ] + [
            _grant(3_000 + i, beneficiary_nif=None, person_id=7000 + i) for i in range(30)
        ])
        conn.commit()
        conn.execute("ANALYZE grants")
        conn.commit()
        for key in ("nif:A00000007", "idp:7007", "idp:9999"):
            for name in ("grants", "by_grantor", "by_call"):
                try:
                    conn.execute("SET LOCAL jit = off")
                    row = conn.execute(
                        "EXPLAIN (FORMAT JSON) " + dossier._COMMON_QUERIES[name],
                        dossier.query_parameters(key)).fetchone()
                finally:
                    conn.rollback()
                assert row is not None
                nodes = _plan_nodes(row[0][0]["Plan"])
                whole = [n for n in nodes
                         if n["Node Type"] == "Seq Scan" and n.get("Relation Name") == "grants"]
                assert not whole, (key, name)
                if key.startswith("nif:"):
                    assert "grants_beneficiary_nif_current_idx" in {
                        n.get("Index Name") for n in nodes}, (key, name)
        f = dossier.read_dossier(conn, "nif:A00000007")
        assert f.grants.n == 11  # ten with the NIF and the one without, of the same person id


def _plan_nodes(plan: dict) -> list[dict]:
    """Every node of `plan`, `InitPlan` and `SubPlan` included."""
    return [plan] + [node for child in plan.get("Plans", []) for node in _plan_nodes(child)]


class TestTheCompanionsAndThePeriod:
    def test_every_row_without_a_window_and_only_those(self, seeded):
        expected = seeded.execute(
            "SELECT ledger, figure, day_window, numerator, denominator, population"
            " FROM v_coverage WHERE day_window IS NULL ORDER BY ledger DESC, figure"
        ).fetchall()
        seeded.rollback()
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        assert list(f.companions) == expected
        assert {row[0] for row in f.companions} == {"grants", "contracts"}

    def test_the_period_brings_both_figures_and_no_other_with_a_window(self, seeded):
        # Without seeded windows `period` is empty. The seeded grants also give rows with a
        # window for figures `period` must leave out.
        _seed_swept_window(seeded, "2025-01-15", "2025-02-01T12:00:00Z")
        _seed_boe_observation(
            seeded, "2025-01-15", declared=3, stored=3,
            observed_at="2025-01-15T10:00:00Z",
        )
        seeded.commit()
        with_window = seeded.execute(
            "SELECT ledger, figure, day_window, numerator, denominator, population"
            " FROM v_coverage WHERE day_window IS NOT NULL ORDER BY ledger DESC, day_window, figure"
        ).fetchall()
        seeded.rollback()
        f = dossier.read_dossier(seeded, f"nif:{NIF_BOTH}")
        assert {row[1] for row in f.period} == set(dossier.PERIOD_FIGURES)
        assert sorted(f.period, key=repr) == sorted(
            (row for row in with_window if row[1] in dossier.PERIOD_FIGURES), key=repr
        )
        assert any(row[1] not in dossier.PERIOD_FIGURES for row in with_window)


class TestStoredCoverage:
    """`saved` reads the three coverage blocks from `mv_coverage` and `mv_coverage_pages`. The
    entity's own totals stay live. The seed comes after migrating, so `recompute` fills the stored
    views."""

    KEY = f"nif:{NIF_BOTH}"

    @pytest.fixture
    def recomputed(self, seeded):
        _seed_swept_window(seeded, "2025-01-15", "2025-02-01T12:00:00Z")
        _seed_boe_observation(
            seeded, "2025-01-15", declared=3, stored=3, observed_at="2025-01-15T10:00:00Z")
        seeded.commit()
        recompute(seeded)
        return seeded

    def test_the_stored_coverage_is_the_live_one(self, recomputed):
        stored = dossier.read_dossier(recomputed, self.KEY, saved=True)
        assert stored == dossier.read_dossier(recomputed, self.KEY)
        assert stored.companions and stored.period and stored.page_companions

    def test_the_stored_one_does_not_read_the_live_views(self, recomputed):
        before = dossier.read_dossier(recomputed, self.KEY)
        recomputed.execute("ALTER VIEW v_coverage RENAME TO renamed_v_coverage")
        recomputed.execute("ALTER VIEW v_coverage_pages RENAME TO renamed_v_coverage_pages")
        recomputed.commit()
        assert dossier.read_dossier(recomputed, self.KEY, saved=True) == before

    def test_without_the_stored_views_it_names_one(self, recomputed):
        remove(recomputed)
        with pytest.raises(IncompleteSchema, match="mv_coverage"):
            dossier.read_dossier(recomputed, self.KEY, saved=True)
        # A live read does not need the stored views.
        assert dossier.read_dossier(recomputed, self.KEY).companions

    def test_tables_given_by_the_caller_are_required_as_given(self, recomputed):
        with pytest.raises(IncompleteSchema, match="no_such_table"):
            dossier.read_dossier(recomputed, self.KEY, saved=True, tables=("no_such_table",))


class TestByNameInBothLedgers:
    def test_contracts_only_is_found_by_its_name(self, seeded):
        # In `contracts` only, so it needs `search_awardees`.
        assert dossier.resolve(seeded, Text("solo boe")) == dossier.UniqueKey(f"nif:{NIF_BOE_ONLY}")

    def test_the_same_nif_in_both_ledgers_is_one_key(self, seeded):
        # The entity of `NIF_BOTH` and its two contracts (one NIF in lower case) merge into
        # one key.
        assert dossier.resolve(seeded, Text("empresa de prueba")) == dossier.UniqueKey(
            f"nif:{NIF_BOTH}"
        )

    def test_an_entity_and_another_awardee_are_two_candidates(self, conn):
        # One only in grants, one only in contracts. Neither is chosen, and ordering by the sum
        # of the counts would put the second first.
        _seed_grants(conn, [
            _grant(0, beneficiary_nif=NIF_OTHER, person_id=4001,
                   beneficiary_raw=f"{NIF_OTHER} FUNDACION ALCORNOQUE"),
        ])
        _seed_contracts(conn, [
            _contract(10 + i, awardee_nif=NIF_BOE_ONLY,
                      awardee_raw="ALCORNOQUE OBRAS, S.A.")
            for i in range(3)
        ])
        entities.project_entities(conn)
        conn.commit()
        r = dossier.resolve(conn, Text("alcornoque"))
        assert isinstance(r, dossier.Candidates) and r.total == 2
        assert r.rows == (
            (f"nif:{NIF_OTHER}", f"{NIF_OTHER} FUNDACION ALCORNOQUE", 1, 1, None, None),
            (f"nif:{NIF_BOE_ONLY}", "ALCORNOQUE OBRAS, S.A.", None, None, 1, 3),
        )

    def test_the_key_in_both_ledgers_carries_the_two_tallies_apart(self, conn):
        # The merged row keeps each ledger's counts apart.
        _seed_grants(conn, [
            _grant(0, beneficiary_nif=NIF_BOTH, person_id=4101,
                   beneficiary_raw=f"{NIF_BOTH} ALCORNOQUE SA"),
            _grant(1, beneficiary_nif=NIF_OTHER, person_id=4102,
                   beneficiary_raw=f"{NIF_OTHER} ALCORNOQUE DOS"),
        ])
        _seed_contracts(conn, [
            _contract(20, awardee_nif=NIF_BOTH, awardee_raw="ALCORNOQUE, S.A."),
            _contract(21, awardee_nif=NIF_BOTH, awardee_raw="ALCORNOQUE, S.A."),
        ])
        entities.project_entities(conn)
        conn.commit()
        r = dossier.resolve(conn, Text("alcornoque"))
        merged = next(f for f in r.rows if f[0] == f"nif:{NIF_BOTH}")
        assert merged[2:] == (1, 1, 1, 2)

    def test_the_masked_is_not_a_candidate_but_is_counted(self, conn):
        # Rows without a dossier are counted, never offered as candidates.
        _seed_contracts(conn, [
            _contract(30, awardee_nif="****0891*", awardee_raw="Alcornoque Garcia"),
            _contract(31, awardee_nif=None, awardee_raw="Alcornoque Perez"),
        ])
        conn.commit()
        assert dossier.resolve(conn, Text("alcornoque")) == dossier.NothingFound(without_dossier=2)

        _seed_contracts(conn, [
            _contract(32, awardee_nif=NIF_BOE_ONLY, awardee_raw="ALCORNOQUE, S.A."),
        ])
        conn.commit()
        assert dossier.resolve(conn, Text("alcornoque")) == dossier.UniqueKey(
            f"nif:{NIF_BOE_ONLY}", without_dossier=2
        )
