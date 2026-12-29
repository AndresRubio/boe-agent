"""The schema of the entity dimension: where the criterion is that a guard exists, the
test checks that it refuses, by the exact constraint name. Rows are inserted raw,
since the guard under test belongs to the column.

The values are measured ones: `Q2866001G` is the Spanish Red Cross (5,867 grants,
133 spellings, one person_id), `U02560001` a real UTE with 180 grants, 6276670 the
person_id of `000001045470 RYANAIR LTD`, and the refused identifiers come verbatim
from the measured rows without a NIF."""

import string

import psycopg
import pytest

from boe_agent.domain import nif as nif_module
from boe_agent.domain.entity_kind import KINDS
from tests.support.catalog import not_null_columns_of, constraints_and_indexes_of

#: The 36 possible first characters, so no list of "good" letters is kept by hand.
_ALPHABET_AND_DIGITS = list(string.ascii_uppercase) + list(string.digits)


def _is_published_shape(value: str) -> bool:
    """Does `domain.nif` recognise this as one of the three published Spanish NIF forms?"""
    return bool(
        nif_module.DNI.match(value)
        or nif_module.NIE.match(value)
        or nif_module.CIF.match(value)
    )


@pytest.fixture
def conn(migrated_connection):
    """A connection with the migrations applied."""
    return migrated_connection


# --- `entities` ---------------------------------------------------------------

#: A complete valid entity. Each test changes only what it means to break. The
#: generated columns `key`, `legal_form` and `is_ute` are absent.
VALID_ENTITY = {
    "nif": "Q2866001G",
    "person_id": 5543201,
    "preferred_name": "CRUZ ROJA ESPANOLA",
    "preferred_name_source": "bdns",
}

#: An organisation with no extractable Spanish NIF, keyed by the source's person id.
ENTITY_WITHOUT_NIF = {
    "nif": None,
    "person_id": 6276670,
    "preferred_name": "RYANAIR LTD",
    "preferred_name_source": "bdns",
}


def _insert_entity(conn, with_spelling: bool = True, **overrides) -> None:
    """An entity and the spelling its `preferred_name` comes from, without which the
    `COMMIT` refuses it. `with_spelling=False` writes only the entity."""
    row = {**VALID_ENTITY, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO entities ({', '.join(columns)}) VALUES ({placeholders})", row
    )
    if with_spelling:
        conn.execute(
            "INSERT INTO entity_names "
            "  (entity_key, name_raw, source, occurrences) "
            "SELECT key, preferred_name, preferred_name_source, 1 "
            "FROM entities WHERE preferred_name = %(preferred_name)s",
            row,
        )


def _key_of(conn, preferred_name: str) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT key FROM entities WHERE preferred_name = %s",
            (preferred_name,),
        )
        (key,) = cur.fetchone()
    return key


def _count_entities(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM entities")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestEntityKeyOfTwoProvenances:
    """198 of 29,413 measured organisations (0.673%) have no Spanish NIF, and one synthetic
    entity per source would merge 31 that BDNS keeps apart by person_id."""

    def test_an_entity_with_nif_is_keyed_by_the_nif(self, conn):
        """The NIF wins over `person_id`, an internal BDNS id that BOE does not publish."""
        _insert_entity(conn)
        conn.commit()
        assert _key_of(conn, "CRUZ ROJA ESPANOLA") == "nif:Q2866001G"

    def test_an_entity_without_nif_is_keyed_by_its_person_id(self, conn):
        _insert_entity(conn, **ENTITY_WITHOUT_NIF)
        conn.commit()
        assert _key_of(conn, "RYANAIR LTD") == "idp:6276670"

    def test_without_nif_and_without_person_id_there_is_no_usable_key(self, conn):
        """The PRIMARY KEY says it: a CHECK beside it could never be reached."""
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insert_entity(conn, nif=None, person_id=None)
        assert excinfo.value.diag.column_name == "key"
        conn.rollback()

    def test_no_provenance_fabricates_a_nif(self, conn):
        _insert_entity(conn, **ENTITY_WITHOUT_NIF)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT nif, legal_form, is_ute FROM entities")
            assert cur.fetchall() == [(None, None, None)]


@pytest.mark.db
class TestEntityKeyIsNotAmbiguous:
    """Two entities cannot collide and one entity cannot produce two keys."""

    def test_the_two_key_spaces_are_disjoint_by_construction(self, conn):
        """`'nif:'` and `'idp:'` differ for every value. The adversarial case is a person_id
        equal to the digits of a NIF."""
        _insert_entity(conn, nif="J44511038", preferred_name="WITH NIF")
        _insert_entity(
            conn, nif=None, person_id=44511038, preferred_name="WITHOUT NIF"
        )
        conn.commit()

        assert _key_of(conn, "WITH NIF") == "nif:J44511038"
        assert _key_of(conn, "WITHOUT NIF") == "idp:44511038"
        with conn.cursor() as cur:
            cur.execute("SELECT count(DISTINCT key), count(*) FROM entities")
            assert cur.fetchone() == (2, 2)


    def test_the_same_entity_cannot_go_in_twice_with_another_name(self, conn):
        _insert_entity(conn)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_entity(conn, preferred_name="CREU ROJA ESPANYOLA")
        assert excinfo.value.diag.constraint_name == "entities_pkey"
        conn.rollback()
        assert _count_entities(conn) == 1

    def test_the_same_entity_with_and_without_nif_cannot_split_in_two(self, conn):
        """The two keys differ, so `entities_person_id_unique` closes this, not the PK."""
        _insert_entity(conn, nif="Q2866001G", person_id=5543201)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_entity(
                conn, nif=None, person_id=5543201, preferred_name="THE SAME, NO NIF"
            )
        assert excinfo.value.diag.constraint_name == "entities_person_id_unique"
        conn.rollback()
        assert _count_entities(conn) == 1


@pytest.mark.db
class TestEntityGeneratedColumns:
    """There is no value a writer could get wrong."""

    @pytest.mark.parametrize(
        "column_name,value",
        [("key", "nif:SOMETHING-ELSE"), ("legal_form", "X"), ("is_ute", True)],
    )
    def test_a_generated_column_cannot_be_written(self, conn, column_name, value):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insert_entity(conn, **{column_name: value})
        conn.rollback()


@pytest.mark.db
class TestEntityPersonIdPositive:
    """A sentinel `person_id` would merge every unknown one under a single row."""

    @pytest.mark.parametrize("person_id", [0, -1])
    def test_a_sentinel_is_not_a_person_id(self, conn, person_id):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity(conn, nif=None, person_id=person_id)
        assert excinfo.value.diag.constraint_name == "entities_person_id_positive"
        conn.rollback()


@pytest.mark.db
class TestEntityPersonIdUnique:
    """The measured 1:1 between NIF and person_id, as a property of the schema."""

    def test_two_entities_cannot_share_a_person_id(self, conn):
        _insert_entity(conn, nif="Q2866001G", person_id=5543201)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_entity(
                conn, nif="J44511038", person_id=5543201, preferred_name="ANOTHER"
            )
        assert excinfo.value.diag.constraint_name == "entities_person_id_unique"
        conn.rollback()
        assert _count_entities(conn) == 1


@pytest.mark.db
class TestEntityPreferredName:
    """The mask CHECK is duplicated on purpose from `grants`, so the classification the
    caller brings is not trusted."""

    def test_an_empty_name_is_not_a_name(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity(conn, preferred_name="")
        assert (
            excinfo.value.diag.constraint_name == "entities_preferred_name_not_empty"
        )
        conn.rollback()

    def test_a_masked_natural_person_does_not_reach_the_names_table(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity(conn, preferred_name="***7919** SYNTHETIC PERSON 001")
        assert (
            excinfo.value.diag.constraint_name
            == "entities_preferred_name_not_masked"
        )
        conn.rollback()

    def test_an_asterisk_in_any_position_is_also_refused(self, conn):
        """The pattern is `'%*%'`. It does refuse some real legal persons: see the comment on
        `grants_beneficiary_not_masked` in `0007`."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity(conn, preferred_name="SEA STAR * ASSOCIATION")
        assert (
            excinfo.value.diag.constraint_name
            == "entities_preferred_name_not_masked"
        )
        conn.rollback()


# --- `entity_names` -----------------------------------------------------------

#: A valid spelling, different from the one `_insert_entity` writes: the Catalan form
#: of the name. `entity_key` is filled in by each test.
VALID_ENTITY_NAME = {
    "name_raw": "CREU ROJA ESPANYOLA",
    "source": "bdns",
    "occurrences": 4,
}


def _insert_entity_name(conn, **overrides) -> None:
    row = {**VALID_ENTITY_NAME, **overrides}
    columns = list(row.keys())
    placeholders = ", ".join(f"%({c})s" for c in columns)
    conn.execute(
        f"INSERT INTO entity_names ({', '.join(columns)}) VALUES ({placeholders})",
        row,
    )


def _count_names(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM entity_names")
        (n,) = cur.fetchone()
    return n


@pytest.fixture
def conn_with_entity(conn):
    """`conn` with a committed entity, and its key."""
    _insert_entity(conn)
    conn.commit()
    return conn, _key_of(conn, "CRUZ ROJA ESPANOLA")


@pytest.mark.db
class TestEntityNamePointsAtAnEntity:
    """This FK can be declared because it goes from derived rows to derived rows."""

    def test_a_spelling_without_entity_is_refused(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            _insert_entity_name(conn, entity_key="nif:Q2866001G")
        assert excinfo.value.diag.constraint_name == "entity_names_entity_fk"
        conn.rollback()


@pytest.mark.db
class TestEntityNameValidSource:
    """Two sources, because there are two ledgers."""

    @pytest.mark.parametrize("source", ["BDNS", "", "bdns ", "another"])
    def test_anything_else_is_refused(self, conn_with_entity, source):
        conn, key = conn_with_entity
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity_name(conn, entity_key=key, source=source)
        assert excinfo.value.diag.constraint_name == "entity_names_source_valid"
        conn.rollback()

    def test_the_closed_set_is_exactly_those_two(self, conn):
        """Asks the database, not a list written by hand."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'entity_names_source_valid'"
            )
            (definition,) = cur.fetchone()
        assert "'bdns'" in definition and "'boe'" in definition
        assert definition.count("'") == 4, definition


@pytest.mark.db
class TestEntityRawNameNeitherEmptyNorMasked:
    """The widest surface of the dimension: every observed spelling."""

    def test_an_empty_spelling_is_not_a_spelling(self, conn_with_entity):
        conn, key = conn_with_entity
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity_name(conn, entity_key=key, name_raw="")
        assert excinfo.value.diag.constraint_name == "entity_names_name_raw_not_empty"
        conn.rollback()

    @pytest.mark.parametrize(
        "name_raw",
        [
            "***7919** SYNTHETIC PERSON 001",
            "  ***7919** SYNTHETIC PERSON 001",
            "SEA STAR * ASSOCIATION",
            "ENDS IN ASTERISK *",
        ],
    )
    def test_no_masked_spelling_arrives(self, conn_with_entity, name_raw):
        conn, key = conn_with_entity
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity_name(
                conn, entity_key=key, name_raw=name_raw
            )
        assert (
            excinfo.value.diag.constraint_name == "entity_names_name_raw_not_masked"
        )
        conn.rollback()

    def test_mojibake_does_pass_and_has_to_pass(self, conn_with_entity):
        """Store what the source said: this mojibake is one of those measured for
        `Q2866001G`, and corrupt is not forbidden."""
        conn, key = conn_with_entity
        _insert_entity_name(
            conn, entity_key=key, name_raw="CRUZ ROJA ESPAÃ‘OLA"
        )
        conn.commit()
        assert _count_names(conn) == 2


@pytest.mark.db
class TestEntityNameTimes:
    """Zero is legitimate: a retained spelling whose only grant was superseded."""

    def test_a_retained_spelling_without_current_rows_is_still_there(
        self, conn_with_entity
    ):
        conn, key = conn_with_entity
        _insert_entity_name(conn, entity_key=key, occurrences=0)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT occurrences FROM entity_names WHERE name_raw = %s",
                (VALID_ENTITY_NAME["name_raw"],),
            )
            assert cur.fetchone() == (0,)

    def test_a_negative_tally_counts_nothing(self, conn_with_entity):
        conn, key = conn_with_entity
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity_name(conn, entity_key=key, occurrences=-1)
        assert (
            excinfo.value.diag.constraint_name == "entity_names_times_not_negative"
        )
        conn.rollback()


@pytest.mark.db
class TestEntityNameGrain:
    """Reprojecting cannot duplicate a spelling; the count goes in `occurrences`."""

    def test_the_same_spelling_from_the_same_source_is_not_duplicated(self, conn_with_entity):
        conn, key = conn_with_entity
        _insert_entity_name(conn, entity_key=key)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insert_entity_name(conn, entity_key=key, occurrences=99)
        assert excinfo.value.diag.constraint_name == "entity_names_grain"
        conn.rollback()
        assert _count_names(conn) == 2

    def test_the_same_spelling_from_another_source_is_another_observation(
        self, conn_with_entity
    ):
        conn, key = conn_with_entity
        _insert_entity_name(conn, entity_key=key, source="bdns")
        _insert_entity_name(conn, entity_key=key, source="boe")
        conn.commit()
        assert _count_names(conn) == 3


# --- completeness -------------------------------------------------------------


@pytest.mark.db
class TestEntityConstraintCompleteness:
    """Every constraint, loose index and NOT NULL column of the two tables. It takes
    `pg_constraint`, `pg_index` and `attnotnull`, since no one of them sees all three."""

    def test_entities_has_exactly_the_expected_constraints_and_indexes(
        self, conn
    ):
        assert constraints_and_indexes_of(conn, "entities") == {
            "entities_pkey",
            "entities_person_id_unique",
            "entities_nif_is_a_published_shape",
            "entities_person_id_positive",
            "entities_preferred_name_not_empty",
            "entities_preferred_name_not_masked",
            # A deferred FK: only `pg_constraint` shows it.
            "entities_preferred_name_observed",
            # From `0016`; the index only shows in `pg_index`.
            "entities_kind_in_closed_set",
            "entities_by_kind",
            # The GIN behind `search_entities`, not unique.
            "entities_search_idx",
        }
        # No `UNIQUE (nif)`: redundant with the PK, since `'nif:' || nif` is injective.

    def test_entity_names_has_exactly_the_expected_constraints_and_indexes(
        self, conn
    ):
        assert constraints_and_indexes_of(conn, "entity_names") == {
            "entity_names_pkey",
            "entity_names_grain",
            "entity_names_entity_fk",
            "entity_names_source_valid",
            "entity_names_name_raw_not_empty",
            "entity_names_name_raw_not_masked",
            "entity_names_times_not_negative",
            # The GIN behind `search_entities`, over the normalised form.
            "entity_names_search_idx",
        }
        # No index on `entity_key`: it leads the unique index of the grain.

    def test_entities_has_exactly_the_expected_not_null_columns(self, conn):
        assert not_null_columns_of(conn, "entities") == {
            "key",
            "preferred_name",
            "preferred_name_source",
            "projected_at",
            "entity_kind",
        }
        # Nullable on purpose: `nif` and `person_id` because each provenance has one,
        # `legal_form` and `is_ute` because nothing is invented without a NIF.

    def test_entity_names_has_exactly_the_expected_not_null_columns(
        self, conn
    ):
        assert not_null_columns_of(conn, "entity_names") == {
            "id",
            "entity_key",
            "name_raw",
            "source",
            "occurrences",
        }



@pytest.mark.db
class TestShapeOfTheColumns:
    """Which columns exist, their type, their DEFAULT and how each is written, which the
    constraint sets above do not cover. Read from `information_schema`."""

    def _shape_of(self, conn, table_name: str) -> dict[str, tuple]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type, character_maximum_length, "
                "       column_default, is_generated, is_identity "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s",
                (table_name,),
            )
            rows = cur.fetchall()
        return {
            name: (
                kind if length is None else f"{kind}({length})",
                default_value,
                "generated"
                if generated == "ALWAYS"
                else "identity"
                if identity == "YES"
                else "written",
            )
            for name, kind, length, default_value, generated, identity in rows
        }

    def test_entities(self, conn):
        assert self._shape_of(conn, "entities") == {
            "key": ("text", None, "generated"),
            "nif": ("text", None, "written"),
            "person_id": ("bigint", None, "written"),
            "legal_form": ("character(1)", None, "generated"),
            "is_ute": ("boolean", None, "generated"),
            "preferred_name": ("text", None, "written"),
            # No DEFAULT: the projection says which ledger.
            "preferred_name_source": ("text", None, "written"),
            # How old the summary is: DEFAULT on insert, `now()` on update.
            "projected_at": ("timestamp with time zone", "now()", "written"),
            # The unknown kind is written out, never NULL.
            "entity_kind": ("text", "'unclassified'::text", "written"),
        }

    def test_entity_names(self, conn):
        assert self._shape_of(conn, "entity_names") == {
            "id": ("bigint", None, "identity"),
            "entity_key": ("text", None, "written"),
            "name_raw": ("text", None, "written"),
            "source": ("text", None, "written"),
            # No DEFAULT: the projection states the number.
            "occurrences": ("integer", None, "written"),
        }


# --- properties of the schema ---------------------------------------------------


_BLANKS = ["   ", "\t", "\n", " \t\n "]


def _accepts_nif(conn, value: str) -> bool:
    """Does the database accept this `entities.nif`? A savepoint per try."""
    with conn.transaction(force_rollback=True):
        try:
            _insert_entity(conn, nif=value, person_id=None)
        except psycopg.errors.CheckViolation:
            return False
    return True


#: Strings the source did publish as a NIF, or with one of the three forms.
_NIF_THE_SOURCE_PUBLISHES = [
    "Q2866001G",    # Red Cross
    "J44511038",    # from the fixture
    "U02560001",    # the UTE with 180 grants
    "B96863766",    # the longest beneficiary of the fixture
    "12345678Z",    # DNI
    "X1234567L",    # NIE
]

#: Strings that are not a published NIF, each a named way to fail.
_NOT_PUBLISHED_NIFS = [
    "NO-NIF-31",        # a synthetic bucket key
    "BDNS:6276670",     # made from the source's internal id
    "idp:6276670",      # the other key space
    "nif:Q2866001G",    # the key, in the column it comes from
    "I20001568",        # consular register, measured
    "FR381624139",      # French VAT, measured
    "J-07517430-5",     # NIF with hyphens, measured
    "U800349X",         # Andorran NRT, measured: 6 digits, not 7
    "60/142/01058",     # German tax number, measured
    "000001045470",     # numeric foreign identifier, measured
    "",                 # empty
    "   ",              # spaces only
    "Q286001G",         # one digit short
    "Q28660011G",       # one digit long
    "q2866001g",        # lower case
    " Q2866001G",       # leading space
    "Q2866001G ",       # trailing space
    "O2866001G",        # O is not in the CIF class
    "I2866001G",        # nor I
    "T2866001G",        # nor T
    "Q2866001Z",        # control character outside [0-9A-J]
    # Python's `$` matches before a final newline and POSIX's does not: `\Z`.
    "Q2866001G\n",
]


@pytest.mark.db
class TestEntityNifAcceptsExactlyWhatTheSourcePublishes:
    """The database accepts an `entities.nif` if and only if `domain.nif` recognises it, as
    `entities_nif_is_a_published_shape` says. A DNI or NIE goes in on purpose: BDNS
    publishes some natural persons unmasked, and the projection counts them."""

    @pytest.mark.parametrize("value", _NIF_THE_SOURCE_PUBLISHES)
    def test_what_the_oracle_recognises_the_database_accepts(self, conn, value):
        assert _is_published_shape(value), "the corpus says this is a NIF"
        assert _accepts_nif(conn, value)

    @pytest.mark.parametrize("value", _NOT_PUBLISHED_NIFS)
    def test_what_the_oracle_does_not_recognise_the_database_refuses(self, conn, value):
        assert not _is_published_shape(value), "the corpus says this is not"
        assert not _accepts_nif(conn, value)

    def test_the_database_and_the_oracle_agree_over_all_initial_letters(
        self, conn
    ):
        """Every letter and digit as first character, against the oracle."""
        discrepancies = []
        for initial in _ALPHABET_AND_DIGITS:
            candidate = f"{initial}2866001G"
            if _accepts_nif(conn, candidate) != _is_published_shape(candidate):
                discrepancies.append(candidate)
        assert discrepancies == []


@pytest.mark.db
class TestIsUteIsTrueOnlyForTheU:
    """On a published NIF, `is_ute` is true only for the initial `U`. Widening it to `V`
    (A.I.E.) would have marked 475 of 29,215 organisations."""

    def test_exactly_one_initial_letter_raises_the_flag(self, conn):
        raise_flag = []
        for initial in _ALPHABET_AND_DIGITS:
            candidate = f"{initial}2866001G"
            if not _is_published_shape(candidate):
                continue
            _insert_entity(
                conn, nif=candidate, person_id=None, preferred_name=f"E{initial}"
            )
            with conn.cursor() as cur:
                cur.execute("SELECT is_ute FROM entities WHERE nif = %s", (candidate,))
                (flag,) = cur.fetchone()
            if flag:
                raise_flag.append(initial)
        conn.commit()
        assert raise_flag == ["U"]


@pytest.mark.db
class TestAnEntityCanAcquireANifWithoutLosingItsSpellings:
    """An entity without a NIF can acquire one, its key changes, and it must keep its
    spellings."""

    def test_on_acquiring_a_nif_the_spellings_follow_the_entity(self, conn):
        _insert_entity(conn, **ENTITY_WITHOUT_NIF)
        _insert_entity_name(
            conn, entity_key="idp:6276670", name_raw="RYANAIR LIMITED", occurrences=3
        )
        conn.commit()

        conn.execute(
            "UPDATE entities SET nif = %s WHERE person_id = %s", ("A28015865", 6276670)
        )
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT key, legal_form, is_ute FROM entities")
            assert cur.fetchall() == [("nif:A28015865", "A", False)]
            cur.execute(
                "SELECT entity_key, name_raw FROM entity_names "
                "ORDER BY name_raw"
            )
            assert cur.fetchall() == [
                ("nif:A28015865", "RYANAIR LIMITED"),
                ("nif:A28015865", "RYANAIR LTD"),
            ]


@pytest.mark.db
class TestPreferredNameIsAnObservedSpelling:
    """`preferred_name` has to be an observed spelling, so a projection that normalised or
    matched by similarity cannot write a string the source never published."""

    def test_a_never_observed_name_cannot_be_the_preferred(self, conn):
        _insert_entity(
            conn, with_spelling=False, preferred_name="Cruz Roja (normalised)"
        )
        _insert_entity_name(
            conn, entity_key="nif:Q2866001G", name_raw="CRUZ ROJA ESPANOLA"
        )
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            conn.commit()
        assert (
            excinfo.value.diag.constraint_name == "entities_preferred_name_observed"
        )
        conn.rollback()


@pytest.mark.db
class TestANameOfOnlySpacesIsNotAName:
    """`<> ''` would let `'   '` through, which leaves nothing to show."""

    @pytest.mark.parametrize("blank", _BLANKS)
    def test_a_blank_preferred_entity_name_is_refused(self, conn, blank):
        # No automatic spelling, or the other table's guard would be the one to fire.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity(conn, with_spelling=False, preferred_name=blank)
        assert (
            excinfo.value.diag.constraint_name == "entities_preferred_name_not_empty"
        )
        conn.rollback()

    @pytest.mark.parametrize("blank", _BLANKS)
    def test_a_blank_spelling_is_refused(self, conn_with_entity, blank):
        conn, key = conn_with_entity
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insert_entity_name(conn, entity_key=key, name_raw=blank)
        assert excinfo.value.diag.constraint_name == "entity_names_name_raw_not_empty"
        conn.rollback()


class TestTheFixtureFiguresThisFileFreezes:
    """`0008` quotes figures of `grants_2026-09-03.json` and cannot be edited, so this ties
    the two. Needs no database."""

    def _records(self):
        import json
        from pathlib import Path

        fixture_path = (
            Path(__file__).resolve().parents[2]
            / "tests"
            / "fixtures"
            / "grants_2026-09-03.json"
        )
        return json.loads(fixture_path.read_text(encoding="utf-8"))["registros"]

    def test_the_person_id_of_organisations_stays_in_the_cited_range(self):
        organisations = [
            r
            for r in self._records()
            if not r["beneficiario"].strip().startswith("*")
        ]
        ids = [r["idPersona"] for r in organisations]
        assert None not in ids
        assert (min(ids), max(ids)) == (5543201, 22286265)


@pytest.mark.db
class TestLegalFormOnlyForLegalPersons:
    """`legal_form` holds only the seventeen letters of Orden EHA/451/2008 arts. 2-5. K, L
    and M mark natural persons, and a DNI or NIE has no legal form either."""

    #: Read from the module, so moving only it or only the schema turns this red.
    _LEGAL_PERSON_LETTERS = set(nif_module.LEGAL_PERSON_LETTERS)

    def test_only_the_seventeen_letters_of_the_order_give_a_legal_form(self, conn):
        with_shape = set()
        for initial in _ALPHABET_AND_DIGITS:
            candidate = f"{initial}2866001G"
            if not _is_published_shape(candidate):
                continue
            _insert_entity(
                conn, nif=candidate, person_id=None, preferred_name=f"E{initial}"
            )
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT legal_form FROM entities WHERE nif = %s", (candidate,)
                )
                (shape,) = cur.fetchone()
            if shape is not None:
                assert shape == initial, "the published letter is stored unmapped"
                with_shape.add(initial)
        conn.commit()
        assert with_shape == self._LEGAL_PERSON_LETTERS

    @pytest.mark.parametrize(
        "person_nif,what_it_is",
        [
            ("K2866001G", "under 14 (RD 1065/2007 art. 19.2)"),
            ("L2866001G", "Spaniard living abroad (art. 19.2)"),
            ("M2866001G", "foreigner without NIE (art. 20)"),
            ("12345678Z", "DNI: gave the digit '1' as a legal form"),
            ("X1234567L", "NIE"),
        ],
    )
    def test_a_natural_person_marker_is_not_a_legal_form(
        self, conn, person_nif, what_it_is
    ):
        _insert_entity(conn, nif=person_nif, person_id=None)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT legal_form, is_ute FROM entities")
            assert cur.fetchone() == (None, False), what_it_is


# --- nothing rewrites what is written --------------------------------------------


@pytest.mark.db
class TestNothingRewritesWhatIsWritten:
    """A trigger or a rule could rewrite a value before the CHECKs see it, for example
    turning `J-07517430` into a NIF."""

    def _triggers_of(self, conn, table_name: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = to_regclass(%s) AND NOT tgisinternal",
                (table_name,),
            )
            return {row[0] for row in cur.fetchall()}

    def _rules_of(self, conn, table_name: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT rulename FROM pg_rewrite "
                "WHERE ev_class = to_regclass(%s) AND rulename <> '_RETURN'",
                (table_name,),
            )
            return {row[0] for row in cur.fetchall()}

    @pytest.mark.parametrize("table_name", ["entities", "entity_names"])
    def test_no_trigger_intervenes(self, conn, table_name):
        assert self._triggers_of(conn, table_name) == set(), (
            "a trigger can rewrite the value before the CHECKs see it: if one were "
            "needed, it would have to be declared here"
        )

    @pytest.mark.parametrize("table_name", ["entities", "entity_names"])
    def test_no_rule_intervenes(self, conn, table_name):
        assert self._rules_of(conn, table_name) == set()

    def test_the_scanner_sees_a_trigger_when_there_is_one(self, conn):
        """The canary: the four tests above assert an empty set."""
        with conn.cursor() as cur:
            cur.execute(
                "CREATE FUNCTION entities_normalise_nif() RETURNS trigger AS $$ "
                "BEGIN NEW.nif := replace(NEW.nif, '-', ''); RETURN NEW; END; "
                "$$ LANGUAGE plpgsql"
            )
            cur.execute(
                "CREATE TRIGGER entities_normalise_nif BEFORE INSERT ON entities "
                "FOR EACH ROW EXECUTE FUNCTION entities_normalise_nif()"
            )
        assert self._triggers_of(conn, "entities") == {"entities_normalise_nif"}
        # And not for the neighbouring table.
        assert self._triggers_of(conn, "entity_names") == set()
        conn.rollback()

    def test_the_scanner_sees_a_rule_when_there_is_one(self, conn):
        """`pg_rewrite` also holds each view's `_RETURN` rule, so the filter is checked."""
        with conn.cursor() as cur:
            cur.execute(
                "CREATE RULE entities_no_delete AS ON DELETE TO entities DO INSTEAD NOTHING"
            )
        assert self._rules_of(conn, "entities") == {"entities_no_delete"}
        assert self._rules_of(conn, "entity_names") == set()
        conn.rollback()


@pytest.mark.db
class TestIsUteAndLegalFormDivergeAndWhereIsKnown:
    """For a natural person's NIF `is_ute` is false and `legal_form = 'U'` would be NULL: a
    DNI is known not to be a UTE. Everywhere else the two agree."""

    def test_where_there_is_a_legal_form_both_expressions_agree(self, conn):
        for initial in _ALPHABET_AND_DIGITS:
            candidate = f"{initial}2866001G"
            if not _is_published_shape(candidate):
                continue
            _insert_entity(
                conn, nif=candidate, person_id=None, preferred_name=f"E{initial}"
            )
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM entities "
                "WHERE legal_form IS NOT NULL "
                "AND is_ute IS DISTINCT FROM (legal_form = 'U')"
            )
            assert cur.fetchone() == (0,)


@pytest.mark.db
class TestDefaultIsNamedButNotWritten:
    """An `INSERT` can name a generated column with `DEFAULT`."""

    def test_inserting_with_default_lets_the_column_be_computed(self, conn):
        conn.execute(
            "INSERT INTO entities "
            "  (key, nif, person_id, legal_form, is_ute, "
            "   preferred_name, preferred_name_source) "
            "VALUES (DEFAULT, 'U02560001', DEFAULT, DEFAULT, DEFAULT, "
            "        'A REAL UTE', 'bdns')"
        )
        # Checked before the spelling is written, so the failure comes from the value
        # under test and not from the FK.
        with conn.cursor() as cur:
            cur.execute("SELECT key, legal_form, is_ute FROM entities")
            assert cur.fetchone() == ("nif:U02560001", "U", True)

        conn.execute(
            "INSERT INTO entity_names (entity_key, name_raw, source, occurrences) "
            "VALUES ('nif:U02560001', 'A REAL UTE', 'bdns', 1)"
        )
        conn.commit()
        assert _count_entities(conn) == 1


@pytest.mark.db
class TestEntityKind:
    """`entity_kind` is a closed set of five literals, and the unknown one is written out,
    never NULL."""

    def _kind_of_the_only_row(self, conn) -> str | None:
        with conn.cursor() as cur:
            cur.execute("SELECT entity_kind FROM entities")
            (kind,) = cur.fetchone()
        return kind

    def test_a_row_that_does_not_name_the_column_reads_unclassified(self, conn):
        # `VALID_ENTITY` does not name `entity_kind`: the column default.
        _insert_entity(conn)
        kind = self._kind_of_the_only_row(conn)
        assert kind is not None
        assert kind == "unclassified"

    def test_a_kind_outside_the_set_is_refused_by_name(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _insert_entity(conn, entity_kind="natural_person")
        assert exc.value.diag.constraint_name == "entities_kind_in_closed_set"

    @pytest.mark.parametrize("kind", sorted(KINDS))
    def test_every_literal_of_the_module_is_accepted(self, conn, kind):
        _insert_entity(conn, entity_kind=kind)
        conn.commit()
        assert self._kind_of_the_only_row(conn) == kind
