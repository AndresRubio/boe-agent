"""Where `tests.support.migration_text` finds a view's or function's last definition, and
where a body ends.

A search that returns a definition which no longer runs leaves a test comparing against
it and passing.
"""

from __future__ import annotations

import pytest

from tests.support import migration_text
from tests.support.migration_text import constraint_definition, view_body, last_migration_with_function, last_migration_with_view


@pytest.fixture
def migrations(tmp_path, monkeypatch):
    """Writes `{name: sql}` into a throwaway `migrations/`."""
    (tmp_path / "migrations").mkdir()
    monkeypatch.setattr(migration_text, "ROOT", tmp_path)

    def write(files: dict[str, str]) -> None:
        for name, sql in files.items():
            (tmp_path / "migrations" / name).write_text(sql, encoding="utf-8")

    return write


class TestDroppedObjectHasNoLastDefinition:
    def test_a_view_dropped_later_is_a_failure(self, migrations):
        migrations({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW v_x;\n",
        })
        with pytest.raises(AssertionError, match="0002_b.sql drops the view 'v_x'"):
            last_migration_with_view("v_x")

    def test_dropped_and_recreated_in_the_same_migration_is_that_one(self, migrations):
        migrations({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW v_x;\nCREATE VIEW v_x AS SELECT 2;\n",
        })
        assert last_migration_with_view("v_x").name == "0002_b.sql"

    def test_created_then_dropped_in_the_same_migration_is_a_failure(self, migrations):
        migrations({"0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\nDROP VIEW IF EXISTS v_x;\n"})
        with pytest.raises(AssertionError, match="drops"):
            last_migration_with_view("v_x")

    def test_it_counts_inside_a_qualified_list(self, migrations):
        migrations({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW IF EXISTS v_other, public.v_x CASCADE;\n",
        })
        with pytest.raises(AssertionError, match="drops"):
            last_migration_with_view("v_x")

    def test_dropping_another_that_starts_the_same_does_not_count(self, migrations):
        migrations({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "DROP VIEW v_x_bis;\n",
        })
        assert last_migration_with_view("v_x").name == "0001_a.sql"

    def test_a_drop_in_a_comment_does_not_count(self, migrations):
        migrations({
            "0001_a.sql": "CREATE VIEW v_x AS SELECT 1;\n",
            "0002_b.sql": "-- one day: DROP VIEW v_x;\nSELECT 1;\n",
        })
        assert last_migration_with_view("v_x").name == "0001_a.sql"

    def test_a_dropped_function_is_a_failure(self, migrations):
        migrations({
            "0001_a.sql": "CREATE FUNCTION f(t text) RETURNS text LANGUAGE sql AS $$ SELECT t $$;\n",
            "0002_b.sql": "DROP FUNCTION f(text);\n",
        })
        with pytest.raises(AssertionError, match="drops the function 'f'"):
            last_migration_with_function("f")


class TestViewBodyEndsAtItsSemicolon:
    def test_a_semicolon_inside_a_literal_does_not_cut_it(self):
        sql = "CREATE VIEW v_x AS SELECT 'a;b' AS c, 'it''s;' AS d, 2 AS e;\nSELECT 3;\n"
        body = view_body(sql, "v_x")
        assert body.endswith("2 AS e")
        assert "SELECT 3" not in body

    def test_without_a_semicolon_it_reaches_the_end(self):
        assert view_body("CREATE VIEW v_x AS SELECT 1", "v_x").endswith("SELECT 1")


class TestARenamedConstraint:
    ORIGINAL = "CREATE TABLE t (a int, CONSTRAINT old_name CHECK (a > 0));\n"
    RENAME = "ALTER TABLE t RENAME CONSTRAINT old_name TO new_name;\n"

    def test_its_definition_is_the_original_under_the_old_name(self, migrations):
        migrations({"0001_a.sql": self.ORIGINAL, "0002_b.sql": self.RENAME})
        assert constraint_definition("new_name") == (self.ORIGINAL, "old_name")

    def test_a_later_definition_under_the_new_name_wins(self, migrations):
        later = "ALTER TABLE t ADD CONSTRAINT new_name CHECK (a > 1);\n"
        migrations({"0001_a.sql": self.ORIGINAL, "0002_b.sql": self.RENAME, "0003_c.sql": later})
        assert constraint_definition("new_name") == (later, "new_name")

    def test_one_nobody_declares_is_a_failure(self, migrations):
        migrations({"0001_a.sql": self.ORIGINAL})
        with pytest.raises(AssertionError, match="no migration in migrations/ declares"):
            constraint_definition("missing")
